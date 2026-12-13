"""inventory: base service methods."""

from __future__ import annotations
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, joinedload
from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    commit,
    default_church_id,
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
from app.features.inventory.models import (
    InventoryCategory,
    InventoryIssue,
    InventoryIssueLine,
    InventoryItem,
    InventoryLocation,
    InventoryMovement,
    InventoryRequest,
    InventoryRequestLine,
)
from app.features.inventory.schemas import (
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

from ._shared import *  # noqa: F401,F403

class InventoryBaseMixin:
    def church_id(self) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if selected is None:
                # The owner has no single church; the default tenant is the
                # same one the startup seeder guarantees exists.
                return int(default_church_id(self.db))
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
        link: str = "#/inventory",
    ) -> None:
        if background is not None and user_ids:
            background.add_task(
                send_inventory_notification,
                self.church_id(),
                sorted(set(user_ids)),
                title,
                body,
                tag,
                link,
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

    def _location(self, location_id: int) -> InventoryLocation:
        location = (
            scope_church(
                self.db.query(InventoryLocation), InventoryLocation, self.user
            )
            .filter(
                InventoryLocation.id == location_id,
                InventoryLocation.church_id == self.church_id(),
            )
            .first()
        )
        if location is None:
            raise HTTPException(status_code=404, detail="مكان التخزين غير موجود.")
        return location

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

    def _reserved_by_items(
        self, item_ids: list[int], *, exclude_request_id: int | None = None
    ) -> dict[int, int]:
        """الكمية المحجوزة لكل صنف.

        الطلب **المعلّق** بيحجز الكمية المطلوبة على طول، فالصنف بيختفي من
        «المتاح» من لحظة الطلب. لما يتقبل الحجز بيبقى بالكمية المقبولة، ولما
        يتسلم الكمية بتخرج من المخزن (`qty_issued`) فالحجز بيرجع صفر، ولو رجعت
        بالتسليم المسترجع الرصيد بيرجع والمتاح بيزيد تاني. الطلب المرفوض أو
        الملغي مش محجوز.
        """
        if not item_ids:
            return {}
        reserved_qty = case(
            (
                InventoryRequest.status == InvRequestStatus.PENDING,
                InventoryRequestLine.qty_requested,
            ),
            else_=func.coalesce(InventoryRequestLine.qty_approved, 0)
            - InventoryRequestLine.qty_issued,
        )
        query = (
            self.db.query(
                InventoryRequestLine.item_id,
                func.coalesce(func.sum(reserved_qty), 0),
            )
            .join(
                InventoryRequest,
                InventoryRequest.id == InventoryRequestLine.request_id,
            )
        )
        query = scope_church(query, InventoryRequest, self.user).filter(
            InventoryRequest.church_id == self.church_id(),
            InventoryRequest.status.in_(RESERVATION_STATUSES),
            InventoryRequestLine.item_id.in_(item_ids),
        )
        if exclude_request_id is not None:
            query = query.filter(InventoryRequest.id != exclude_request_id)
        rows = query.group_by(InventoryRequestLine.item_id).all()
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
            "location_id": item.location_id,
            "location_name": (
                item.place.name if item.place is not None else item.location
            ),
            "description": item.description,
            "qty_on_hand": item.qty_on_hand,
            "reserved": reserved,
            # حجز أكتر من الرصيد (طلبات معلّقة كتير) بيتعرض صفر مش رقم سالب.
            "available": max(0, item.qty_on_hand - reserved),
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
        location_id: int | None = None,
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
            location_id=location_id,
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
            "location_id": movement.location_id,
            "location_name": (
                movement.place.name if movement.place is not None else None
            ),
            "note": movement.note,
            "created_by_name": (
                movement.creator.display_name if movement.creator is not None else None
            ),
            "created_at": movement.created_at,
            "issue_id": issue_id,
        }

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

    def _request_query(self) -> Query:
        return scope_church(
            self.db.query(InventoryRequest)
            .options(
                joinedload(InventoryRequest.requester).joinedload(User.person),
                joinedload(InventoryRequest.decider).joinedload(User.person),
                joinedload(InventoryRequest.class_),
                joinedload(InventoryRequest.lines)
                .joinedload(InventoryRequestLine.item),
                joinedload(InventoryRequest.lines).joinedload(
                    InventoryRequestLine.requested_category
                ),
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
                    "item_name": (
                        line.item.name if line.item is not None else line.requested_name
                    ),
                    "unit": (
                        line.item.unit if line.item is not None else line.requested_unit
                    )
                    or "قطعة",
                    "qty_requested": line.qty_requested,
                    "qty_approved": line.qty_approved,
                    "qty_issued": line.qty_issued,
                    "note": line.note,
                    "is_new_item": line.item_id is None,
                    "requested_category_id": line.requested_category_id,
                    "requested_category_name": (
                        line.requested_category.name
                        if line.requested_category is not None
                        else None
                    ),
                }
                for line in request.lines
            ],
        }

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
