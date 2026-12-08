from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, joinedload

from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    commit,
    deny,
    ensure_inventory_reader,
    ensure_inventory_staff,
    is_inventory_staff,
    is_unrestricted,
    scope_church,
)
from app.core.notifications.sender import deliver
from app.db.database import SessionLocal
from app.features.school_class.models.school_class import SchoolClass
from app.features.notification.models.notification_inbox import NotificationInbox
from app.features.notification.models.notification_log import NotificationLog
from app.features.notification.models.push_device import PushDevice
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.inventory.models.inventory import (
    InventoryCategory,
    InventoryIssue,
    InventoryIssueLine,
    InventoryItem,
    InventoryMovement,
    InventoryRequest,
    InventoryRequestLine,
)
from app.features.inventory.schemas.inventory import (
    InventoryAdjust,
    InventoryCategoryCreate,
    InventoryCategoryUpdate,
    InventoryIssueCreate,
    InventoryIssueReturn,
    InventoryIssueVoid,
    InventoryItemCreate,
    InventoryItemUpdate,
    InventoryRequestApprove,
    InventoryRequestCreate,
    InventoryRequestReject,
    InventoryStockIn,
    InventoryWriteOff,
)
from app.models.enums import InvMovementType, InvRequestStatus

logger = get_logger(__name__)
CAIRO = ZoneInfo("Africa/Cairo")
ACTIVE_RESERVATION_STATUS = InvRequestStatus.APPROVED


def send_inventory_notification(
    church_id: int,
    user_ids: list[int],
    title: str,
    body: str,
    tag: str,
) -> None:
    """Write bell messages and push asynchronously; notification errors are nonfatal."""
    db = SessionLocal()
    try:
        user_ids = sorted(set(user_ids))
        recipients = {
            user_id
            for (user_id,) in db.query(User.id)
            .filter(User.id.in_(user_ids or [-1]), User.church_id == church_id)
            .all()
        }
        if not recipients:
            return
        log = NotificationLog(
            church_id=church_id,
            kind="inventory",
            title=title,
            body=body,
            link="#/inventory",
            audience="all",
        )
        db.add(log)
        db.flush()
        db.add_all(
            [
                NotificationInbox(
                    church_id=church_id,
                    user_id=user_id,
                    log_id=log.id,
                    kind="inventory",
                    title=title,
                    body=body,
                    link="#/inventory",
                )
                for user_id in recipients
            ]
        )
        db.commit()
        devices = (
            db.query(PushDevice)
            .filter(
                PushDevice.church_id == church_id,
                PushDevice.user_id.in_(recipients),
            )
            .all()
        )
        sent, failed = deliver(
            db, devices, title, body, link="#/inventory", tag=tag
        )
        log.sent, log.failed = sent, failed
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not send inventory notification")
    finally:
        db.close()


class InventoryService(BaseService):
    def church_id(self) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if selected is None:
                deny("اختار الكنيسة أولًا.")
            return int(selected)
        if self.user.church_id is None:
            deny("الحساب غير مرتبط بكنيسة.")
        return int(self.user.church_id)

    def _ensure_reader(self) -> None:
        ensure_inventory_reader(self.db, self.user, self.church_id())

    def _ensure_staff(self) -> None:
        ensure_inventory_staff(self.db, self.user, self.church_id())

    def _notify(
        self,
        background: BackgroundTasks | None,
        user_ids: list[int],
        title: str,
        body: str,
        tag: str,
    ) -> None:
        if background is not None and user_ids:
            background.add_task(
                send_inventory_notification,
                self.church_id(),
                sorted(set(user_ids)),
                title,
                body,
                tag,
            )

    def _inventory_staff_user_ids(self) -> list[int]:
        church_id = self.church_id()
        return [
            user_id
            for (user_id,) in (
                scope_church(
                    self.db.query(User.id)
                    .join(
                        UserAssignment,
                        UserAssignment.person_id == User.person_id,
                    )
                    .join(Role, Role.id == UserAssignment.role_id),
                    User,
                    self.user,
                )
                .filter(
                    User.church_id == church_id,
                    UserAssignment.church_id == church_id,
                    UserAssignment.is_active.is_(True),
                    Role.name == "inventory_assistant",
                )
                .distinct()
                .all()
            )
        ]

    def _commit_conflict(self, context: str, message: str) -> None:
        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            logger.info("Inventory constraint conflict while %s: %s", context, exc.orig)
            raise HTTPException(status_code=409, detail=message) from exc
        except Exception:
            self.db.rollback()
            logger.exception("Database error while %s", context)
            raise HTTPException(
                status_code=500, detail="حدث خطأ أثناء حفظ بيانات المخزن."
            ) from None

    def _category(self, category_id: int) -> InventoryCategory:
        category = (
            scope_church(
                self.db.query(InventoryCategory), InventoryCategory, self.user
            )
            .filter(
                InventoryCategory.id == category_id,
                InventoryCategory.church_id == self.church_id(),
            )
            .first()
        )
        if category is None:
            raise HTTPException(status_code=404, detail="التصنيف غير موجود.")
        return category

    def _item(self, item_id: int, *, active_only: bool = True) -> InventoryItem:
        query = scope_church(
            self.db.query(InventoryItem), InventoryItem, self.user
        ).filter(
            InventoryItem.id == item_id,
            InventoryItem.church_id == self.church_id(),
        )
        if active_only:
            query = query.filter(InventoryItem.is_active.is_(True))
        item = query.first()
        if item is None:
            raise HTTPException(status_code=404, detail="الصنف غير موجود.")
        return item

    def _lock_items(
        self, item_ids: list[int], *, active_only: bool = True
    ) -> dict[int, InventoryItem]:
        wanted = sorted(set(item_ids))
        if not wanted:
            return {}
        query = scope_church(
            self.db.query(InventoryItem), InventoryItem, self.user
        ).filter(
            InventoryItem.id.in_(wanted),
            InventoryItem.church_id == self.church_id(),
        )
        if active_only:
            query = query.filter(InventoryItem.is_active.is_(True))
        rows = query.order_by(InventoryItem.id).with_for_update().all()
        found = {row.id: row for row in rows}
        if len(found) != len(wanted):
            raise HTTPException(
                status_code=404, detail="يوجد صنف غير موجود أو خارج الكنيسة."
            )
        return found

    def _reserved_by_items(self, item_ids: list[int]) -> dict[int, int]:
        if not item_ids:
            return {}
        query = (
            self.db.query(
                InventoryRequestLine.item_id,
                func.coalesce(
                    func.sum(
                        InventoryRequestLine.qty_approved
                        - InventoryRequestLine.qty_issued
                    ),
                    0,
                ),
            )
            .join(
                InventoryRequest,
                InventoryRequest.id == InventoryRequestLine.request_id,
            )
        )
        rows = (
            scope_church(
                query, InventoryRequest, self.user
            )
            .filter(
                InventoryRequest.church_id == self.church_id(),
                InventoryRequest.status == ACTIVE_RESERVATION_STATUS,
                InventoryRequestLine.item_id.in_(item_ids),
                InventoryRequestLine.qty_approved > 0,
            )
            .group_by(InventoryRequestLine.item_id)
            .all()
        )
        return {int(item_id): int(qty or 0) for item_id, qty in rows}

    def _reserved(self, item_id: int) -> int:
        return self._reserved_by_items([item_id]).get(item_id, 0)

    @staticmethod
    def _availability_shortages(
        items: dict[int, InventoryItem],
        reserved: dict[int, int],
        desired: dict[int, int],
    ) -> list[dict[str, Any]]:
        shortages = []
        for item_id, quantity in desired.items():
            available = items[item_id].qty_on_hand - reserved.get(item_id, 0)
            if quantity > available:
                shortages.append(
                    {
                        "item_id": item_id,
                        "item_name": items[item_id].name,
                        "available": available,
                        "requested_to_approve": quantity,
                    }
                )
        return shortages

    def _item_data(
        self, item: InventoryItem, reserved: int, category_name: str | None
    ) -> dict[str, Any]:
        return {
            "id": item.id,
            "name": item.name,
            "category_id": item.category_id,
            "category_name": category_name,
            "unit": item.unit,
            "is_returnable": item.is_returnable,
            "low_stock_threshold": item.low_stock_threshold,
            "location": item.location,
            "description": item.description,
            "qty_on_hand": item.qty_on_hand,
            "reserved": reserved,
            "available": item.qty_on_hand - reserved,
            "is_low": (
                item.low_stock_threshold is not None
                and item.qty_on_hand <= item.low_stock_threshold
            ),
            "is_active": item.is_active,
        }

    def _category_names(self, category_ids: list[int]) -> dict[int, str]:
        if not category_ids:
            return {}
        rows = (
            scope_church(
                self.db.query(InventoryCategory.id, InventoryCategory.name),
                InventoryCategory,
                self.user,
            )
            .filter(
                InventoryCategory.church_id == self.church_id(),
                InventoryCategory.id.in_(category_ids),
            )
            .all()
        )
        return {category_id: name for category_id, name in rows}

    def _apply_movement(
        self,
        item: InventoryItem,
        movement_type: InvMovementType,
        qty: int,
        *,
        note: str | None = None,
        issue_line_id: int | None = None,
        person_id: int | None = None,
    ) -> InventoryMovement:
        if qty == 0:
            raise HTTPException(status_code=422, detail="كمية الحركة لا يمكن أن تكون صفرًا.")
        new_balance = item.qty_on_hand + qty
        if new_balance < 0:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"الرصيد مش كفاية للصنف «{item.name}»: "
                    f"المتاح {item.qty_on_hand} والمطلوب {-qty}."
                ),
            )
        item.qty_on_hand = new_balance
        movement = InventoryMovement(
            church_id=item.church_id,
            item_id=item.id,
            type=movement_type,
            qty=qty,
            issue_line_id=issue_line_id,
            person_id=person_id,
            note=note,
            created_by=self.user_id,
        )
        self.db.add(movement)
        return movement

    def _movement_out(self, movement: InventoryMovement) -> dict:
        issue_id = None
        if movement.issue_line_id is not None:
            issue_id = (
                scope_church(
                    self.db.query(InventoryIssueLine.issue_id)
                    .join(
                        InventoryIssue,
                        InventoryIssue.id == InventoryIssueLine.issue_id,
                    ),
                    InventoryIssue,
                    self.user,
                )
                .filter(
                    InventoryIssue.church_id == self.church_id(),
                    InventoryIssueLine.id == movement.issue_line_id,
                )
                .scalar()
            )
        return {
            "id": movement.id,
            "item_id": movement.item_id,
            "item_name": movement.item.name,
            "type": movement.type,
            "qty": movement.qty,
            "person_name": (
                movement.person.full_name if movement.person is not None else None
            ),
            "note": movement.note,
            "created_by_name": (
                movement.creator.display_name if movement.creator is not None else None
            ),
            "created_at": movement.created_at,
            "issue_id": issue_id,
        }

    # -------------------------------------------------------------- categories
    def list_categories(self) -> list[dict]:
        self._ensure_reader()
        rows = (
            scope_church(
                self.db.query(InventoryCategory), InventoryCategory, self.user
            )
            .filter(InventoryCategory.church_id == self.church_id())
            .order_by(InventoryCategory.name, InventoryCategory.id)
            .all()
        )
        return [
            {"id": row.id, "name": row.name, "created_at": row.created_at}
            for row in rows
        ]

    @staticmethod
    def _category_data(category: InventoryCategory) -> dict:
        return {
            "id": category.id,
            "name": category.name,
            "created_at": category.created_at,
        }

    def create_category(self, data: InventoryCategoryCreate) -> dict:
        self._ensure_staff()
        category = InventoryCategory(
            church_id=self.church_id(), name=data.name.strip()
        )
        self.db.add(category)
        self._commit_conflict("create inventory category", "التصنيف موجود بالفعل.")
        self.db.refresh(category)
        return self._category_data(category)

    def update_category(
        self, category_id: int, data: InventoryCategoryUpdate
    ) -> dict:
        self._ensure_staff()
        category = self._category(category_id)
        if data.name is not None:
            category.name = data.name.strip()
        self._commit_conflict("update inventory category", "التصنيف موجود بالفعل.")
        self.db.refresh(category)
        return self._category_data(category)

    def delete_category(self, category_id: int) -> None:
        self._ensure_staff()
        category = self._category(category_id)
        used = (
            scope_church(
                self.db.query(InventoryItem.id),
                InventoryItem,
                self.user,
            )
            .filter(
                InventoryItem.church_id == self.church_id(),
                InventoryItem.category_id == category.id,
            )
            .first()
        )
        if used is not None:
            raise HTTPException(
                status_code=409,
                detail="لا يمكن حذف تصنيف مرتبط بأصناف. انقل الأصناف أولًا.",
            )
        self.db.delete(category)
        commit(self.db, f"delete inventory category id={category_id}")

    # ------------------------------------------------------------------- items
    def _ensure_unique_item_name(
        self, name: str, *, exclude_id: int | None = None
    ) -> None:
        query = scope_church(
            self.db.query(InventoryItem.id), InventoryItem, self.user
        ).filter(
            InventoryItem.church_id == self.church_id(),
            InventoryItem.is_active.is_(True),
            func.lower(InventoryItem.name) == name.strip().lower(),
        )
        if exclude_id is not None:
            query = query.filter(InventoryItem.id != exclude_id)
        if query.first() is not None:
            raise HTTPException(
                status_code=409, detail="يوجد صنف نشط بالاسم نفسه."
            )

    def create_item(self, data: InventoryItemCreate) -> dict:
        self._ensure_staff()
        name = data.name.strip()
        self._ensure_unique_item_name(name)
        if data.category_id is not None:
            self._category(data.category_id)
        item = InventoryItem(
            church_id=self.church_id(),
            category_id=data.category_id,
            name=name,
            description=data.description,
            unit=data.unit.strip(),
            is_returnable=data.is_returnable,
            low_stock_threshold=data.low_stock_threshold,
            location=data.location,
            qty_on_hand=0,
        )
        self.db.add(item)
        try:
            self.db.flush()
            if data.initial_qty > 0:
                self._apply_movement(
                    item,
                    InvMovementType.IN,
                    data.initial_qty,
                    note="رصيد افتتاحي",
                )
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=409, detail="يوجد صنف نشط بالاسم نفسه."
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        self.db.refresh(item)
        return self._item_detail(item)

    def _item_detail(self, item: InventoryItem) -> dict:
        reserved = self._reserved(item.id)
        category_names = self._category_names(
            [item.category_id] if item.category_id is not None else []
        )
        return self._item_data(
            item, reserved, category_names.get(item.category_id)
        )

    def list_items(
        self,
        *,
        q: str | None,
        category_id: int | None,
        returnable: bool | None,
        low_stock: bool | None,
        available_only: bool,
    ) -> list[dict]:
        self._ensure_reader()
        query = scope_church(
            self.db.query(InventoryItem), InventoryItem, self.user
        ).filter(
            InventoryItem.church_id == self.church_id(),
            InventoryItem.is_active.is_(True),
        )
        if q:
            query = query.filter(InventoryItem.name.ilike(f"%{q.strip()}%"))
        if category_id is not None:
            self._category(category_id)
            query = query.filter(InventoryItem.category_id == category_id)
        if returnable is not None:
            query = query.filter(InventoryItem.is_returnable.is_(returnable))
        items = query.order_by(InventoryItem.name, InventoryItem.id).all()
        reserved = self._reserved_by_items([item.id for item in items])
        category_names = self._category_names(
            [item.category_id for item in items if item.category_id is not None]
        )
        result = []
        for item in items:
            item_data = self._item_data(
                item,
                reserved.get(item.id, 0),
                category_names.get(item.category_id),
            )
            if low_stock is True and not item_data["is_low"]:
                continue
            if low_stock is False and item_data["is_low"]:
                continue
            if available_only and item_data["available"] <= 0:
                continue
            result.append(item_data)
        return result

    def get_item(self, item_id: int) -> dict:
        self._ensure_reader()
        return self._item_detail(self._item(item_id))

    def update_item(self, item_id: int, data: InventoryItemUpdate) -> dict:
        self._ensure_staff()
        item = self._item(item_id)
        fields = data.model_dump(exclude_unset=True)
        if "name" in fields and fields["name"] is not None:
            fields["name"] = fields["name"].strip()
            self._ensure_unique_item_name(fields["name"], exclude_id=item.id)
        if "category_id" in fields and fields["category_id"] is not None:
            self._category(fields["category_id"])
        for field, value in fields.items():
            if field == "unit" and value is not None:
                value = value.strip()
            setattr(item, field, value)
        self._commit_conflict("update inventory item", "يوجد صنف نشط بالاسم نفسه.")
        self.db.refresh(item)
        return self._item_detail(item)

    def delete_item(self, item_id: int) -> None:
        self._ensure_staff()
        item = self._lock_items([item_id])[item_id]
        if self._reserved(item.id) > 0:
            raise HTTPException(
                status_code=409,
                detail="لا يمكن حذف صنف عليه طلبات مقبولة لم تُسلّم بالكامل.",
            )
        item.is_active = False
        commit(self.db, f"soft delete inventory item id={item_id}")

    # ------------------------------------------------------------- stock ledger
    def stock_in(self, data: InventoryStockIn) -> list[dict]:
        self._ensure_staff()
        items = self._lock_items([line.item_id for line in data.lines])
        movements = [
            self._apply_movement(
                items[line.item_id],
                InvMovementType.IN,
                line.qty,
                note=data.note,
            )
            for line in data.lines
        ]
        self._commit_conflict("inventory stock-in", "تعذر تسجيل حركة المخزون.")
        for movement in movements:
            self.db.refresh(movement)
        return [self._movement_out(row) for row in movements]

    def adjust_item(self, item_id: int, data: InventoryAdjust) -> dict:
        self._ensure_staff()
        item = self._lock_items([item_id])[item_id]
        delta = data.new_qty - item.qty_on_hand
        if delta == 0:
            raise HTTPException(
                status_code=422, detail="الجرد مطابق للرصيد الحالي ولا يحتاج حركة."
            )
        movement = self._apply_movement(
            item, InvMovementType.ADJUST, delta, note=data.reason.strip()
        )
        self._commit_conflict("adjust inventory item", "تعذر تسجيل التسوية.")
        self.db.refresh(movement)
        return self._movement_out(movement)

    def write_off_item(self, item_id: int, data: InventoryWriteOff) -> dict:
        self._ensure_staff()
        item = self._lock_items([item_id])[item_id]
        movement = self._apply_movement(
            item,
            InvMovementType.WRITE_OFF,
            -data.qty,
            note=data.reason.strip(),
        )
        self._commit_conflict("write off inventory item", "الرصيد مش كفاية للإتلاف.")
        self.db.refresh(movement)
        return self._movement_out(movement)

    def list_movements(
        self,
        *,
        item_id: int | None,
        movement_type: InvMovementType | None,
        person_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict]:
        self._ensure_staff()
        self._validate_date_range(date_from, date_to)
        query = scope_church(
            self.db.query(InventoryMovement)
            .join(InventoryItem, InventoryItem.id == InventoryMovement.item_id)
            .options(
                joinedload(InventoryMovement.item),
                joinedload(InventoryMovement.person),
                joinedload(InventoryMovement.creator).joinedload(User.person),
            ),
            InventoryMovement,
            self.user,
        ).filter(InventoryMovement.church_id == self.church_id())
        if item_id is not None:
            self._item(item_id, active_only=False)
            query = query.filter(InventoryMovement.item_id == item_id)
        if movement_type is not None:
            query = query.filter(InventoryMovement.type == movement_type)
        if person_id is not None:
            self._person(person_id)
            query = query.filter(InventoryMovement.person_id == person_id)
        if date_from is not None:
            query = query.filter(
                InventoryMovement.created_at >= self._day_start(date_from)
            )
        if date_to is not None:
            query = query.filter(
                InventoryMovement.created_at < self._day_start(date_to + timedelta(days=1))
            )
        rows = query.order_by(
            InventoryMovement.created_at.desc(), InventoryMovement.id.desc()
        ).all()
        return [self._movement_out(row) for row in rows]

    def _person(self, person_id: int) -> Person:
        person = (
            scope_church(self.db.query(Person), Person, self.user)
            .filter(Person.id == person_id, Person.church_id == self.church_id())
            .first()
        )
        if person is None:
            raise HTTPException(status_code=404, detail="الشخص غير موجود في الكنيسة.")
        return person

    @staticmethod
    def _day_start(day: date) -> datetime:
        return datetime.combine(day, time.min, tzinfo=CAIRO)

    @staticmethod
    def _validate_date_range(
        date_from: date | None, date_to: date | None
    ) -> None:
        if date_from is not None and date_to is not None and date_from > date_to:
            raise HTTPException(
                status_code=422,
                detail="تاريخ البداية لا يمكن أن يكون بعد تاريخ النهاية.",
            )

    # ---------------------------------------------------------------- requests
    def _request_query(self) -> Query:
        return scope_church(
            self.db.query(InventoryRequest)
            .options(
                joinedload(InventoryRequest.requester).joinedload(User.person),
                joinedload(InventoryRequest.decider).joinedload(User.person),
                joinedload(InventoryRequest.class_),
                joinedload(InventoryRequest.lines)
                .joinedload(InventoryRequestLine.item),
            ),
            InventoryRequest,
            self.user,
        ).filter(InventoryRequest.church_id == self.church_id())

    def _request(self, request_id: int) -> InventoryRequest:
        request = (
            self._request_query()
            .filter(InventoryRequest.id == request_id)
            .first()
        )
        if request is None:
            raise HTTPException(status_code=404, detail="الطلب غير موجود.")
        return request

    def _lock_request(self, request_id: int) -> InventoryRequest:
        request = (
            scope_church(
                self.db.query(InventoryRequest), InventoryRequest, self.user
            )
            .filter(
                InventoryRequest.id == request_id,
                InventoryRequest.church_id == self.church_id(),
            )
            .with_for_update()
            .first()
        )
        if request is None:
            raise HTTPException(status_code=404, detail="الطلب غير موجود.")
        return request

    def _request_lines_query(self, request_id: int) -> Query:
        return scope_church(
            self.db.query(InventoryRequestLine)
            .join(
                InventoryRequest,
                InventoryRequest.id == InventoryRequestLine.request_id,
            ),
            InventoryRequest,
            self.user,
        ).filter(
            InventoryRequest.id == request_id,
            InventoryRequest.church_id == self.church_id(),
        )

    def _issue_lines_query(self, issue_id: int) -> Query:
        return scope_church(
            self.db.query(InventoryIssueLine)
            .join(
                InventoryIssue,
                InventoryIssue.id == InventoryIssueLine.issue_id,
            ),
            InventoryIssue,
            self.user,
        ).filter(
            InventoryIssue.id == issue_id,
            InventoryIssue.church_id == self.church_id(),
        )

    def _request_out(self, request: InventoryRequest) -> dict:
        return {
            "id": request.id,
            "requested_by": request.requested_by,
            "requested_by_name": (
                request.requester.display_name if request.requester is not None else None
            ),
            "class_id": request.class_id,
            "class_name": request.class_.name if request.class_ is not None else None,
            "needed_date": request.needed_date,
            "purpose": request.purpose,
            "status": request.status,
            "reject_reason": request.reject_reason,
            "requested_at": request.requested_at,
            "decided_at": request.decided_at,
            "decided_by_name": (
                request.decider.display_name if request.decider is not None else None
            ),
            "lines": [
                {
                    "id": line.id,
                    "item_id": line.item_id,
                    "item_name": line.item.name,
                    "unit": line.item.unit,
                    "qty_requested": line.qty_requested,
                    "qty_approved": line.qty_approved,
                    "qty_issued": line.qty_issued,
                    "note": line.note,
                }
                for line in request.lines
            ],
        }

    def list_requests(
        self,
        *,
        request_status: InvRequestStatus | None,
        mine: bool | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict]:
        self._ensure_reader()
        self._validate_date_range(date_from, date_to)
        staff = is_inventory_staff(self.db, self.user, self.church_id())
        query = self._request_query()
        if request_status is not None:
            query = query.filter(InventoryRequest.status == request_status)
        if not staff or mine is True:
            query = query.filter(InventoryRequest.requested_by == self.user_id)
        if date_from is not None:
            query = query.filter(
                InventoryRequest.requested_at >= self._day_start(date_from)
            )
        if date_to is not None:
            query = query.filter(
                InventoryRequest.requested_at
                < self._day_start(date_to + timedelta(days=1))
            )
        rows = query.order_by(
            InventoryRequest.requested_at.desc(), InventoryRequest.id.desc()
        ).all()
        return [self._request_out(row) for row in rows]

    def get_request(self, request_id: int) -> dict:
        self._ensure_reader()
        request = self._request(request_id)
        if (
            not is_inventory_staff(self.db, self.user, request.church_id)
            and request.requested_by != self.user_id
        ):
            raise HTTPException(status_code=404, detail="الطلب غير موجود.")
        return self._request_out(request)

    def create_request(
        self,
        data: InventoryRequestCreate,
        background: BackgroundTasks | None = None,
    ) -> dict:
        self._ensure_reader()
        if data.class_id is not None:
            school_class = (
                scope_church(self.db.query(SchoolClass), SchoolClass, self.user)
                .filter(
                    SchoolClass.id == data.class_id,
                    SchoolClass.church_id == self.church_id(),
                )
                .first()
            )
            if school_class is None:
                raise HTTPException(status_code=404, detail="الفصل غير موجود.")
        items = self._lock_items([line.item_id for line in data.lines])
        reserved = self._reserved_by_items(list(items))
        for line in data.lines:
            item = items[line.item_id]
            available = item.qty_on_hand - reserved.get(item.id, 0)
            if line.qty > available:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"الكمية المطلوبة من «{item.name}» أكبر من المتاح "
                        f"({available} {item.unit})."
                    ),
                )
        request = InventoryRequest(
            church_id=self.church_id(),
            requested_by=self.user_id,
            class_id=data.class_id,
            needed_date=data.needed_date,
            purpose=data.purpose,
            status=InvRequestStatus.PENDING,
        )
        self.db.add(request)
        self.db.flush()
        for line in data.lines:
            self.db.add(
                InventoryRequestLine(
                    request_id=request.id,
                    item_id=line.item_id,
                    qty_requested=line.qty,
                    note=line.note,
                )
            )
        self._commit_conflict("create inventory request", "تعذر إنشاء الطلب.")
        request = self._request(request.id)
        self._notify(
            background,
            self._inventory_staff_user_ids(),
            "طلب جديد من مخزن وسائل الإيضاح",
            f"لديك طلب جديد رقم {request.id}.",
            f"inventory-request-{request.id}",
        )
        return self._request_out(request)

    def approve_request(
        self,
        request_id: int,
        data: InventoryRequestApprove | None,
        background: BackgroundTasks | None = None,
    ) -> dict:
        self._ensure_staff()
        initial = self._request(request_id)
        items = self._lock_items([line.item_id for line in initial.lines])
        request = self._lock_request(request_id)
        if request.status != InvRequestStatus.PENDING:
            raise HTTPException(
                status_code=409, detail="لا يمكن قبول الطلب في حالته الحالية."
            )
        lines = (
            self._request_lines_query(request.id)
            .order_by(InventoryRequestLine.item_id, InventoryRequestLine.id)
            .with_for_update()
            .all()
        )
        requested_values = {
            row.line_id: row.qty_approved for row in data.lines
        } if data is not None and data.lines is not None else {}
        line_ids = {line.id for line in lines}
        if any(line_id not in line_ids for line_id in requested_values):
            raise HTTPException(status_code=422, detail="سطر الطلب غير تابع لهذا الطلب.")
        desired: dict[int, int] = {}
        for line in lines:
            quantity = requested_values.get(line.id, line.qty_requested)
            if quantity > line.qty_requested:
                raise HTTPException(
                    status_code=422,
                    detail=f"الكمية المقبولة لا يمكن أن تتجاوز المطلوبة للصنف رقم {line.item_id}.",
                )
            desired[line.item_id] = desired.get(line.item_id, 0) + quantity
        reserved = self._reserved_by_items(list(items))
        shortages = self._availability_shortages(items, reserved, desired)
        if shortages:
            raise HTTPException(
                status_code=409,
                detail={"message": "الرصيد المتاح لا يكفي لقبول الطلب.", "shortages": shortages},
            )
        for line in lines:
            line.qty_approved = requested_values.get(line.id, line.qty_requested)
        request.status = (
            InvRequestStatus.APPROVED
            if any(line.qty_approved and line.qty_approved > 0 for line in lines)
            else InvRequestStatus.REJECTED
        )
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id
        request.reject_reason = (
            "تم رفض جميع الأصناف."
            if request.status == InvRequestStatus.REJECTED
            else None
        )
        self._commit_conflict("approve inventory request", "تعذر قبول الطلب.")
        self._notify(
            background,
            [request.requested_by],
            "تم تحديث طلب المخزن",
            f"تم اتخاذ قرار بشأن طلبك رقم {request.id}.",
            f"inventory-request-{request.id}",
        )
        return self._request_out(self._request(request.id))

    def reject_request(
        self,
        request_id: int,
        data: InventoryRequestReject | None,
        background: BackgroundTasks | None = None,
    ) -> dict:
        self._ensure_staff()
        request = self._lock_request(request_id)
        if request.status != InvRequestStatus.PENDING:
            raise HTTPException(
                status_code=409, detail="لا يمكن رفض الطلب في حالته الحالية."
            )
        request.status = InvRequestStatus.REJECTED
        request.reject_reason = data.reason.strip() if data and data.reason else None
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id
        self._commit_conflict("reject inventory request", "تعذر رفض الطلب.")
        self._notify(
            background,
            [request.requested_by],
            "تم رفض طلب المخزن",
            f"تم رفض طلبك رقم {request.id}.",
            f"inventory-request-{request.id}",
        )
        return self._request_out(self._request(request.id))

    def cancel_request(self, request_id: int) -> dict:
        self._ensure_reader()
        request = self._lock_request(request_id)
        staff = is_inventory_staff(self.db, self.user, request.church_id)
        if not staff and request.requested_by != self.user_id:
            raise HTTPException(status_code=404, detail="الطلب غير موجود.")
        if request.status not in (
            InvRequestStatus.PENDING,
            InvRequestStatus.APPROVED,
        ):
            raise HTTPException(
                status_code=409, detail="لا يمكن إلغاء الطلب في حالته الحالية."
            )
        request_lines = self._request_lines_query(request.id).all()
        if request.status == InvRequestStatus.APPROVED and any(
            line.qty_issued > 0 for line in request_lines
        ):
            raise HTTPException(
                status_code=409,
                detail="لا يمكن إلغاء طلب تم تسليم جزء منه أو كله.",
            )
        request.status = InvRequestStatus.CANCELLED
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id if staff else None
        commit(self.db, f"cancel inventory request id={request_id}")
        return self._request_out(self._request(request.id))

    def close_request(self, request_id: int) -> dict:
        self._ensure_staff()
        request = self._lock_request(request_id)
        if request.status != InvRequestStatus.APPROVED:
            raise HTTPException(
                status_code=409, detail="لا يمكن إغلاق الطلب في حالته الحالية."
            )
        request.status = InvRequestStatus.COMPLETED
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id
        commit(self.db, f"close inventory request id={request_id}")
        return self._request_out(self._request(request.id))

    @staticmethod
    def _complete_request_if_issued(request: InventoryRequest) -> None:
        approved_lines = [
            line
            for line in request.lines
            if line.qty_approved is not None and line.qty_approved > 0
        ]
        if (
            request.status == InvRequestStatus.APPROVED
            and approved_lines
            and all(line.qty_issued >= line.qty_approved for line in approved_lines)
        ):
            request.status = InvRequestStatus.COMPLETED

    @staticmethod
    def _assert_issue_voidable(lines: list[InventoryIssueLine]) -> None:
        if any(line.qty_returned or line.qty_lost for line in lines):
            raise HTTPException(
                status_code=409,
                detail="لا يمكن إلغاء التسليم بعد تسجيل استرجاع أو فقد.",
            )

    # ------------------------------------------------------------------ issues
    def _issue_query(self) -> Query:
        return scope_church(
            self.db.query(InventoryIssue)
            .options(
                joinedload(InventoryIssue.recipient),
                joinedload(InventoryIssue.issuer).joinedload(User.person),
                joinedload(InventoryIssue.voider).joinedload(User.person),
                joinedload(InventoryIssue.lines).joinedload(InventoryIssueLine.item),
            ),
            InventoryIssue,
            self.user,
        ).filter(InventoryIssue.church_id == self.church_id())

    def _issue(self, issue_id: int) -> InventoryIssue:
        issue = (
            self._issue_query().filter(InventoryIssue.id == issue_id).first()
        )
        if issue is None:
            raise HTTPException(status_code=404, detail="سجل التسليم غير موجود.")
        return issue

    def _issue_out(self, issue: InventoryIssue) -> dict:
        return {
            "id": issue.id,
            "issued_to_person_id": issue.issued_to_person_id,
            "person_name": issue.recipient.full_name,
            "issued_by_name": (
                issue.issuer.display_name if issue.issuer is not None else None
            ),
            "issued_at": issue.issued_at,
            "request_id": issue.request_id,
            "expected_return_date": issue.expected_return_date,
            "note": issue.note,
            "voided_at": issue.voided_at,
            "voided_by_name": (
                issue.voider.display_name if issue.voider is not None else None
            ),
            "void_reason": issue.void_reason,
            "lines": [
                {
                    "id": line.id,
                    "item_id": line.item_id,
                    "item_name": line.item.name,
                    "unit": line.item.unit,
                    "qty": line.qty,
                    "is_returnable": line.is_returnable,
                    "qty_returned": line.qty_returned,
                    "qty_lost": line.qty_lost,
                    "remaining": line.qty - line.qty_returned - line.qty_lost,
                }
                for line in issue.lines
            ],
        }

    def _ensure_non_boy_assignment(self, person_id: int) -> None:
        assignment = (
            scope_church(
                self.db.query(UserAssignment.id)
                .join(Role, Role.id == UserAssignment.role_id),
                UserAssignment,
                self.user,
            )
            .filter(
                UserAssignment.person_id == person_id,
                UserAssignment.church_id == self.church_id(),
                UserAssignment.is_active.is_(True),
                Role.name != "BOY",
            )
            .first()
        )
        if assignment is None:
            raise HTTPException(
                status_code=422,
                detail="المستلم يجب أن يكون خادمًا أو أمينًا له تعيين نشط بالكنيسة.",
            )

    def list_issues(
        self,
        *,
        person_id: int | None,
        request_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict]:
        self._ensure_staff()
        self._validate_date_range(date_from, date_to)
        query = self._issue_query()
        if person_id is not None:
            self._person(person_id)
            query = query.filter(InventoryIssue.issued_to_person_id == person_id)
        if request_id is not None:
            request = self._request(request_id)
            query = query.filter(InventoryIssue.request_id == request.id)
        if date_from is not None:
            query = query.filter(
                InventoryIssue.issued_at >= self._day_start(date_from)
            )
        if date_to is not None:
            query = query.filter(
                InventoryIssue.issued_at
                < self._day_start(date_to + timedelta(days=1))
            )
        rows = query.order_by(
            InventoryIssue.issued_at.desc(), InventoryIssue.id.desc()
        ).all()
        return [self._issue_out(row) for row in rows]

    def get_issue(self, issue_id: int) -> dict:
        self._ensure_staff()
        return self._issue_out(self._issue(issue_id))

    def create_issue(
        self, data: InventoryIssueCreate
    ) -> dict:
        self._ensure_staff()
        recipient = self._person(data.issued_to_person_id)
        self._ensure_non_boy_assignment(recipient.id)
        today = datetime.now(CAIRO).date()
        if data.expected_return_date is not None and data.expected_return_date < today:
            raise HTTPException(
                status_code=422,
                detail="تاريخ الإرجاع المتوقع لا يمكن أن يكون قبل النهارده.",
            )

        initial_request = (
            self._request(data.request_id) if data.request_id is not None else None
        )
        if initial_request is not None and initial_request.status != InvRequestStatus.APPROVED:
            raise HTTPException(
                status_code=409, detail="لا يمكن التسليم إلا من طلب مقبول."
            )
        items = self._lock_items([line.item_id for line in data.lines])

        request = None
        request_lines: dict[int, InventoryRequestLine] = {}
        if data.request_id is not None:
            request = (
                scope_church(
                    self.db.query(InventoryRequest),
                    InventoryRequest,
                    self.user,
                )
                .filter(
                    InventoryRequest.id == data.request_id,
                    InventoryRequest.church_id == self.church_id(),
                )
                .with_for_update()
                .first()
            )
            if request is None:
                raise HTTPException(status_code=404, detail="الطلب غير موجود.")
            if request.status != InvRequestStatus.APPROVED:
                raise HTTPException(
                    status_code=409, detail="لا يمكن التسليم إلا من طلب مقبول."
                )
            request_rows = (
                self._request_lines_query(request.id)
                .order_by(InventoryRequestLine.item_id, InventoryRequestLine.id)
                .with_for_update()
                .all()
            )
            request_lines = {row.item_id: row for row in request_rows}

        line_data: list[tuple[Any, InventoryItem, InventoryRequestLine | None]] = []
        reserved = self._reserved_by_items(list(items))
        for line in data.lines:
            item = items[line.item_id]
            request_line = None
            if request is not None:
                request_line = request_lines.get(line.item_id)
                if (
                    request_line is None
                    or (
                        line.request_line_id is not None
                        and request_line.id != line.request_line_id
                    )
                ):
                    raise HTTPException(
                        status_code=422,
                        detail=f"سطر الصنف «{item.name}» غير تابع للطلب.",
                    )
                approved = request_line.qty_approved or 0
                if line.qty > approved - request_line.qty_issued:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"الكمية المتبقية في طلب الصنف «{item.name}» "
                            f"هي {max(approved - request_line.qty_issued, 0)}."
                        ),
                    )
                if line.qty > item.qty_on_hand:
                    raise HTTPException(
                        status_code=409,
                        detail=f"الرصيد مش كفاية للصنف «{item.name}».",
                    )
            else:
                if line.request_line_id is not None:
                    raise HTTPException(
                        status_code=422,
                        detail="لا يمكن ربط سطر طلب بتسليم مباشر.",
                    )
                available = item.qty_on_hand - reserved.get(item.id, 0)
                if line.qty > available:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"الرصيد المتاح للصنف «{item.name}» بعد حجز الطلبات "
                            f"هو {available}."
                        ),
                    )
            line_data.append((line, item, request_line))

        issue = InventoryIssue(
            church_id=self.church_id(),
            issued_to_person_id=recipient.id,
            issued_by=self.user_id,
            request_id=request.id if request is not None else None,
            expected_return_date=data.expected_return_date,
            note=data.note,
        )
        self.db.add(issue)
        self.db.flush()
        for line, item, request_line in line_data:
            issue_line = InventoryIssueLine(
                issue_id=issue.id,
                item_id=item.id,
                request_line_id=request_line.id if request_line is not None else None,
                qty=line.qty,
                is_returnable=(
                    item.is_returnable
                    if line.is_returnable is None
                    else line.is_returnable
                ),
            )
            self.db.add(issue_line)
            self.db.flush()
            self._apply_movement(
                item,
                InvMovementType.OUT,
                -line.qty,
                note=data.note,
                issue_line_id=issue_line.id,
                person_id=recipient.id,
            )
            if request_line is not None:
                request_line.qty_issued += line.qty
        if request is not None:
            self._complete_request_if_issued(request)
        self._commit_conflict(
            "create inventory issue",
            "الرصيد مش كفاية أو تغيرت حالة الطلب أثناء التسليم.",
        )
        return self._issue_out(self._issue(issue.id))

    def return_issue(
        self, issue_id: int, data: InventoryIssueReturn
    ) -> dict:
        self._ensure_staff()
        initial = self._issue(issue_id)
        item_ids = [line.item_id for line in initial.lines]
        items = self._lock_items(item_ids, active_only=False)
        issue = (
            scope_church(
                self.db.query(InventoryIssue),
                InventoryIssue,
                self.user,
            )
            .filter(
                InventoryIssue.id == issue_id,
                InventoryIssue.church_id == self.church_id(),
            )
            .with_for_update()
            .first()
        )
        if issue is None:
            raise HTTPException(status_code=404, detail="سجل التسليم غير موجود.")
        if issue.voided_at is not None:
            raise HTTPException(status_code=409, detail="التسليم ملغي بالفعل.")
        lines = (
            self._issue_lines_query(issue.id)
            .order_by(InventoryIssueLine.item_id, InventoryIssueLine.id)
            .with_for_update()
            .all()
        )
        by_id = {line.id: line for line in lines}
        if data.returned_by_person_id is not None:
            returner = self._person(data.returned_by_person_id)
            self._ensure_non_boy_assignment(returner.id)
            returned_by = returner.id
        else:
            returned_by = issue.issued_to_person_id
        for entry in data.lines:
            line = by_id.get(entry.issue_line_id)
            if line is None:
                raise HTTPException(
                    status_code=404, detail="سطر التسليم غير موجود."
                )
            if not line.is_returnable:
                raise HTTPException(
                    status_code=409, detail="هذا الصنف غير قابل للاسترجاع."
                )
            remaining = line.qty - line.qty_returned - line.qty_lost
            quantity = entry.qty_returned + entry.qty_lost
            if quantity > remaining:
                raise HTTPException(
                    status_code=409,
                    detail=f"المتبقي للسطر {line.id} هو {remaining} فقط.",
                )
            line.qty_returned += entry.qty_returned
            line.qty_lost += entry.qty_lost
            if entry.qty_returned:
                self._apply_movement(
                    items[line.item_id],
                    InvMovementType.RETURN,
                    entry.qty_returned,
                    note=entry.note,
                    issue_line_id=line.id,
                    person_id=returned_by,
                )
        self._commit_conflict("return inventory issue", "تعذر تسجيل الاستلام.")
        return self._issue_out(self._issue(issue.id))

    def void_issue(self, issue_id: int, data: InventoryIssueVoid) -> dict:
        self._ensure_staff()
        initial = self._issue(issue_id)
        items = self._lock_items(
            [line.item_id for line in initial.lines], active_only=False
        )
        issue = (
            scope_church(
                self.db.query(InventoryIssue),
                InventoryIssue,
                self.user,
            )
            .filter(
                InventoryIssue.id == issue_id,
                InventoryIssue.church_id == self.church_id(),
            )
            .with_for_update()
            .first()
        )
        if issue is None:
            raise HTTPException(status_code=404, detail="سجل التسليم غير موجود.")
        if issue.voided_at is not None:
            raise HTTPException(status_code=409, detail="التسليم ملغي بالفعل.")
        lines = (
            self._issue_lines_query(issue.id)
            .order_by(InventoryIssueLine.item_id, InventoryIssueLine.id)
            .with_for_update()
            .all()
        )
        self._assert_issue_voidable(lines)
        for line in lines:
            self._apply_movement(
                items[line.item_id],
                InvMovementType.IN,
                line.qty,
                note=f"إلغاء تسليم: {data.reason.strip()}",
                issue_line_id=line.id,
                person_id=issue.issued_to_person_id,
            )
            if line.request_line_id is not None:
                request_line = (
                    self._request_lines_query(issue.request_id)
                    .filter(InventoryRequestLine.id == line.request_line_id)
                    .with_for_update()
                    .first()
                )
                if request_line is not None:
                    request_line.qty_issued = max(
                        0, request_line.qty_issued - line.qty
                    )
        if issue.request_id is not None:
            request = (
                scope_church(
                    self.db.query(InventoryRequest),
                    InventoryRequest,
                    self.user,
                )
                .filter(
                    InventoryRequest.id == issue.request_id,
                    InventoryRequest.church_id == self.church_id(),
                )
                .with_for_update()
                .first()
            )
            if (
                request is not None
                and request.status == InvRequestStatus.COMPLETED
            ):
                request.status = InvRequestStatus.APPROVED
                request.decided_at = datetime.now(CAIRO)
                request.decided_by = self.user_id
        issue.voided_at = datetime.now(CAIRO)
        issue.voided_by = self.user_id
        issue.void_reason = data.reason.strip()
        self._commit_conflict("void inventory issue", "تعذر إلغاء التسليم.")
        return self._issue_out(self._issue(issue.id))

    def outstanding(
        self,
        *,
        person_id: int | None,
        item_id: int | None,
        overdue: bool | None,
        mine: bool | None,
    ) -> list[dict]:
        self._ensure_reader()
        staff = is_inventory_staff(self.db, self.user, self.church_id())
        if item_id is not None:
            self._item(item_id, active_only=False)
        query = (
            self.db.query(InventoryIssueLine, InventoryIssue, InventoryItem, Person)
            .join(InventoryIssue, InventoryIssue.id == InventoryIssueLine.issue_id)
            .join(InventoryItem, InventoryItem.id == InventoryIssueLine.item_id)
            .join(Person, Person.id == InventoryIssue.issued_to_person_id)
        )
        query = scope_church(query, InventoryIssue, self.user).filter(
            InventoryIssue.church_id == self.church_id(),
            InventoryIssue.voided_at.is_(None),
            InventoryIssueLine.is_returnable.is_(True),
            InventoryIssueLine.qty > (
                InventoryIssueLine.qty_returned + InventoryIssueLine.qty_lost
            ),
        )
        if not staff:
            if self.user.person_id is None:
                return []
            if person_id is not None and person_id != self.user.person_id:
                raise HTTPException(status_code=404, detail="سجلات الاسترجاع غير موجودة.")
            query = query.filter(
                InventoryIssue.issued_to_person_id == self.user.person_id
            )
        elif person_id is not None:
            self._person(person_id)
            query = query.filter(InventoryIssue.issued_to_person_id == person_id)
        if mine is True and self.user.person_id is not None:
            query = query.filter(
                InventoryIssue.issued_to_person_id == self.user.person_id
            )
        if item_id is not None:
            query = query.filter(InventoryIssueLine.item_id == item_id)
        today = datetime.now(CAIRO).date()
        if overdue is True:
            query = query.filter(InventoryIssue.expected_return_date < today)
        elif overdue is False:
            query = query.filter(
                or_(
                    InventoryIssue.expected_return_date.is_(None),
                    InventoryIssue.expected_return_date >= today,
                )
            )
        rows = query.order_by(
            InventoryIssue.expected_return_date.asc().nulls_last(),
            InventoryIssue.issued_at.asc(),
            InventoryIssueLine.id.asc(),
        ).all()
        result = []
        for line, issue, item, person in rows:
            remaining = line.qty - line.qty_returned - line.qty_lost
            is_overdue = (
                issue.expected_return_date is not None
                and issue.expected_return_date < today
            )
            result.append(
                {
                    "issue_id": issue.id,
                    "issued_at": issue.issued_at,
                    "person_id": person.id,
                    "person_name": person.full_name,
                    "item_id": item.id,
                    "item_name": item.name,
                    "unit": item.unit,
                    "qty": line.qty,
                    "qty_returned": line.qty_returned,
                    "qty_lost": line.qty_lost,
                    "remaining": remaining,
                    "expected_return_date": issue.expected_return_date,
                    "is_overdue": is_overdue,
                    "days_out": max((today - issue.issued_at.astimezone(CAIRO).date()).days, 0),
                }
            )
        return result

    def summary(self) -> dict:
        self._ensure_staff()
        church_id = self.church_id()
        items = scope_church(
            self.db.query(InventoryItem), InventoryItem, self.user
        ).filter(
            InventoryItem.church_id == church_id,
            InventoryItem.is_active.is_(True),
        )
        items_count = items.count()
        low_stock_count = items.filter(
            InventoryItem.low_stock_threshold.is_not(None),
            InventoryItem.qty_on_hand <= InventoryItem.low_stock_threshold,
        ).count()
        requests = scope_church(
            self.db.query(InventoryRequest), InventoryRequest, self.user
        ).filter(InventoryRequest.church_id == church_id)
        pending_requests = requests.filter(
            InventoryRequest.status == InvRequestStatus.PENDING
        ).count()
        approved_waiting_issue = (
            self.db.query(func.count(func.distinct(InventoryRequest.id)))
            .join(
                InventoryRequestLine,
                InventoryRequestLine.request_id == InventoryRequest.id,
            )
        )
        approved_waiting_issue = scope_church(
            approved_waiting_issue, InventoryRequest, self.user
        ).filter(
            InventoryRequest.church_id == church_id,
            InventoryRequest.status == InvRequestStatus.APPROVED,
            InventoryRequestLine.qty_approved > InventoryRequestLine.qty_issued,
        ).scalar() or 0
        outstanding_query = (
            self.db.query(InventoryIssueLine.id, InventoryIssue.expected_return_date)
            .join(InventoryIssue, InventoryIssue.id == InventoryIssueLine.issue_id)
        )
        outstanding_query = scope_church(
            outstanding_query, InventoryIssue, self.user
        ).filter(
            InventoryIssue.church_id == church_id,
            InventoryIssue.voided_at.is_(None),
            InventoryIssueLine.is_returnable.is_(True),
            InventoryIssueLine.qty
            > InventoryIssueLine.qty_returned + InventoryIssueLine.qty_lost,
        )
        today = datetime.now(CAIRO).date()
        outstanding_lines = outstanding_query.count()
        overdue_lines = outstanding_query.filter(
            InventoryIssue.expected_return_date < today
        ).count()
        return {
            "items_count": items_count,
            "low_stock_count": low_stock_count,
            "pending_requests": pending_requests,
            "approved_waiting_issue": int(approved_waiting_issue),
            "outstanding_lines": outstanding_lines,
            "overdue_lines": overdue_lines,
        }


