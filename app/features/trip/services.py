"""Trips (الرحلات) - رحلات الأولاد والخدام في جدول واحد.

``target_type`` = ``"boy"`` | ``"teacher"``:
  * رحلة الأولاد: يكتبها أي موظف (الخادم/أمين الفصل لفصله فقط).
  * رحلة الخدام: للمديرين فقط (ADMIN فأعلى) قراءةً وكتابةً.
"""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import and_, or_
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    STAFF,
    apply_update,
    commit,
    deny,
    effective_role_enums,
    ensure_manager,
    ensure_my_class,
    has_role,
    is_manager,
    my_class_ids,
    owner_class_id,
    scope_church,
    target_church_id,
)
from app.features.school_class.models.school_class import SchoolClass
from app.features.subscription.models.subscription import Subscription
from app.features.trip.models.trip import Trip
from app.features.trip.models.trip_assignment import TripAssignment
from app.features.trip.schemas.trip import TripCreate, TripUpdate
from app.models.enums import RoleEnum

TARGET_TYPES = ("boy", "teacher")


class TripService(BaseService):
    """القراءة مقسمة على الفصول، ورحلات الخدام مرئية للمديرين فقط.

    الكتابة:
      - الخادم / أمين الفصل يضيف رحلة (أولاد) لفصله فقط.
      - أمين المرحلة يضيف رحلة لأي فصل من فصوله.
      - أبونا / السوبر أدمين يختار أي فصل.
      - حساب الولد فقط مرفوض تمامًا.
      - رحلة الخدام (target_type=teacher) تحتاج مدير.
    """

    # ------------------------------------------------------------- helpers
    def _visible_targets(self) -> tuple[str, ...]:
        return TARGET_TYPES if is_manager(self.user) else ("boy",)

    def _is_class_bound(self) -> bool:
        """الخادم / أمين الفصل: مقيد بفصله الوحيد."""
        roles = effective_role_enums(self.user)
        return not (
            roles & {RoleEnum.ABONA, RoleEnum.GENERAL_ADMIN, RoleEnum.SUPER_ADMIN}
        )

    @staticmethod
    def _check_target(target_type: str) -> str:
        if target_type not in TARGET_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="نوع الرحلة يجب أن يكون boy أو teacher.",
            )
        return target_type

    def _all_class_ids(self) -> list[int]:
        """كل فصول الكنيسة المتاحة للحساب — رحلة خدام بتخص الكنيسة كلها."""
        allowed = my_class_ids(self.db, self.user)
        if allowed is not None:
            return list(allowed)
        return [
            row[0]
            for row in scope_church(
                self.db.query(SchoolClass.id), SchoolClass, self.user
            ).order_by(SchoolClass.id)
        ]

    def _ensure_class(self, class_id: int) -> None:
        """404 لو الفصل غير موجود، 403 لو خارج نطاقك."""
        if self.db.get(SchoolClass, class_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الفصل غير موجود.",
            )
        ensure_my_class(self.db, self.user, class_id)

    # --------------------------------------------------------------- reads
    def query(self) -> Query:
        targets = self._visible_targets()
        # كل الفصول والأنواع بتاعة الرحلة في trip_assigns، مش على صف الرحلة
        query = scope_church(self.db.query(Trip), Trip, self.user).filter(
            Trip.assignments.any(TripAssignment.target_type.in_(targets))
        )
        class_ids = my_class_ids(self.db, self.user)
        if class_ids is not None:
            query = query.filter(
                Trip.assignments.any(
                    TripAssignment.class_id.in_(class_ids or [-1])
                )
            )
        return query

    def list(
        self,
        status: str | None = "active",
        class_id: int | None = None,
        target_type: str | None = None,
    ) -> list[Trip]:
        """Trips in scope, newest first.

        ``target_type`` يفلتر على الأولاد أو الخدام (الخدام للمديرين فقط).
        بدونه: المدير يرى الاتنين وغيره يرى رحلات الأولاد.
        """
        query = self.query()
        if target_type is not None:
            self._check_target(target_type)
            if target_type == "teacher":
                ensure_manager(self.user)
            query = query.filter(
                Trip.assignments.any(TripAssignment.target_type == target_type)
            )
        if class_id is not None:
            self._ensure_class(class_id)
            query = query.filter(
                Trip.assignments.any(TripAssignment.class_id == class_id)
            )
        if status in ("active", "inactive"):
            query = query.filter(Trip.status == status)
        return query.order_by(Trip.created_at.desc(), Trip.id.desc()).all()

    def get(self, trip_id: int) -> Trip:
        trip = self.query().filter(Trip.id == trip_id).first()
        if trip is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الرحلة غير موجودة.",
            )
        return trip

    # -------------------------------------------------------------- writes
    def create(self, data: TripCreate) -> Trip:
        if not has_role(self.user, *STAFF):
            deny("غير مسموح لك بإضافة رحلة.")

        target_type = self._check_target(data.target_type or "boy")
        if target_type == "teacher":
            ensure_manager(self.user)

        requested_classes = list(dict.fromkeys(data.class_ids or []))
        if data.class_id is not None and data.class_id not in requested_classes:
            requested_classes.insert(0, data.class_id)
        if not requested_classes and target_type == "teacher":
            # رحلة الخدام لكل فصول الكنيسة — مفيش فصل محدد
            requested_classes = self._all_class_ids()

        if self._is_class_bound():
            # الخادم أو أمين الفصل: تُفرض الرحلة على فصله فقط
            my_class = owner_class_id(self.db, self.user)
            if my_class is None:
                deny("لا يوجد فصل مرتبط بحسابك.")
            if requested_classes and requested_classes != [my_class]:
                deny("لا يمكنك استهداف فصل غير فصلك.")
            target_class_ids = [my_class]
        else:
            target_class_ids = requested_classes
            if not target_class_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="يجب تحديد فصل واحد على الأقل للرحلة.",
                )

        for class_id in target_class_ids:
            self._ensure_class(class_id)

        effective_class_id = data.class_id or target_class_ids[0]
        name = data.name.strip()
        created_at = data.created_at or date.today()
        self._ensure_no_duplicate(name, created_at, effective_class_id, target_type)

        church_id = target_church_id(
            self.db, self.user, class_id=effective_class_id
        )
        trip = Trip(
            name=name,
            cost=data.cost,
            church_id=church_id,
            created_at=created_at,
            status=data.status or "active",
            recorded_by=self.user_id,
        )
        trip.assignments = [
            TripAssignment(
                church_id=church_id,
                class_id=class_id,
                target_type=target_type,
            )
            for class_id in target_class_ids
        ]
        self.db.add(trip)
        commit(self.db, f"Trip create name={data.name} target={target_type}")
        return trip

    def update(self, trip_id: int, data: TripUpdate) -> Trip:
        trip = self.get(trip_id)  # مقسّم على الفصول + النوع تلقائيًا

        new_name = data.name.strip() if data.name is not None else trip.name
        new_date = data.created_at if data.created_at is not None else trip.created_at
        current_target_type = trip.target_type or "boy"
        current_class_ids = trip.class_ids or []
        new_target_type = self._check_target(
            data.target_type or current_target_type
        )

        if new_target_type != current_target_type:
            ensure_manager(self.user)
            has_subs = (
                self.db.query(Subscription.id)
                .filter(Subscription.trip_id == trip.id)
                .first()
                is not None
            )
            if has_subs:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="لا يمكن تغيير نوع رحلة عليها اشتراكات.",
                )
        elif new_target_type == "teacher":
            ensure_manager(self.user)

        target_class_ids = (
            list(dict.fromkeys(data.class_ids))
            if data.class_ids is not None
            else (
                [data.class_id]
                if data.class_id is not None
                else (current_class_ids or [])
            )
        )
        if not target_class_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="يجب تحديد فصل واحد على الأقل للرحلة.",
            )

        if self._is_class_bound():
            # لا يسمح بنقل رحلة لفصل آخر
            if data.class_id is not None and data.class_id not in current_class_ids:
                deny("غير مسموح لك بنقل رحلة لفصل آخر.")
        for class_id in target_class_ids:
            self._ensure_class(class_id)
        if data.class_id is not None:
            self._ensure_class(data.class_id)

        if (new_name, new_date, target_class_ids, new_target_type) != (
            trip.name,
            trip.created_at,
            current_class_ids,
            current_target_type,
        ):
            self._ensure_no_duplicate(
                new_name,
                new_date,
                target_class_ids[0],
                new_target_type,
                exclude_id=trip_id,
            )

        apply_update(
            trip,
            data,
            skip=("class_ids", "class_id", "created_at", "target_type"),
            strip=("name",),
        )
        trip.created_at = new_date
        self._sync_assignments(trip, target_class_ids, new_target_type)
        commit(self.db, f"Trip update id={trip_id}")
        return trip

    def delete(self, trip_id: int) -> None:
        trip = self.get(trip_id)  # مقسّم على الفصول + النوع تلقائيًا
        self.db.delete(trip)
        commit(self.db, f"Trip delete id={trip_id}")

    def _sync_assignments(
        self, trip: Trip, class_ids: list[int], target_type: str
    ) -> None:
        """تحديث تعيينات الرحلة في مكانها.

        الاستبدال المباشر (delete ثم insert) بيرتطم بقيد التفرد
        ``uq_trip_assigns_trip_class_target`` لأن الحذف بيتنفّذ بعد الإضافة،
        فبنعدّل الموجود ونضيف الناقص ونحذف الزايد.
        """
        wanted = set(class_ids)
        existing = {(a.class_id, a.target_type): a for a in trip.assignments}
        for key, assignment in existing.items():
            if key[0] not in wanted or key[1] != target_type:
                self.db.delete(assignment)
        self.db.flush()
        for class_id in class_ids:
            if (class_id, target_type) in existing:
                continue
            self.db.add(
                TripAssignment(
                    trip_id=trip.id,
                    church_id=trip.church_id,
                    class_id=class_id,
                    target_type=target_type,
                )
            )
        self.db.flush()
        self.db.refresh(trip)

    def _ensure_no_duplicate(
        self,
        name: str,
        created_at: date,
        class_id: int,
        target_type: str,
        exclude_id: int | None = None,
    ) -> None:
        """يمنع رحلة مكررة: نفس الاسم والتاريخ والفصل والنوع."""
        query = self.db.query(Trip).filter(
            Trip.name == name,
            Trip.created_at == created_at,
            Trip.assignments.any(
                and_(
                    TripAssignment.class_id == class_id,
                    TripAssignment.target_type == target_type,
                )
            ),
        )
        if exclude_id is not None:
            query = query.filter(Trip.id != exclude_id)
        if query.first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="رحلة بهذا الاسم والتاريخ موجودة بالفعل لنفس الفصل.",
            )