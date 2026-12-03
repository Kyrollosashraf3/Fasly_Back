"""Compatibility services for servant trips now stored in trips/subscriptions."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Query, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    assignment_ids_for_teachers,
    ensure_manager,
    get_or_404,
    my_class_ids,
    scope_church,
    teacher_ids_for_persons,
)
from app.features.school_class.models.school_class import SchoolClass
from app.features.servant_trip.schemas.servant_trip import (
    ServantTripCreate,
    ServantTripUpdate,
)
from app.features.servant_trip.schemas.servant_trip_subscription import (
    ServantTripSubscriptionCreate,
    ServantTripSubscriptionUpdate,
    ServantTripSummary,
    ServantTripTotal,
)
from app.features.subscription.models.subscription import Subscription
from app.features.subscription.schemas.subscription import (
    SubscriptionCreate,
    SubscriptionUpdate,
)
from app.features.subscription.services import SubscriptionService
from app.features.teacher.models.teacher import Teacher
from app.features.trip.models.trip import Trip
from app.features.trip.models.trip_assignment import TripAssignment
from app.features.trip.schemas.trip import TripCreate, TripUpdate
from app.features.trip.services import TripService
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import SubscriptionTypeEnum


class ServantTripService(BaseService):
    """Keep the former /servant-trips API backed by unified trips."""

    def _query(self) -> Query:
        query = (
            scope_church(
                self.db.query(Trip)
                .outerjoin(TripAssignment, TripAssignment.trip_id == Trip.id),
                Trip,
                self.user,
            )
            .filter(
                or_(
                    Trip.target_type == "teacher",
                    TripAssignment.target_type == "teacher",
                )
            )
        )
        mine = my_class_ids(self.db, self.user)
        if mine is not None:
            query = query.filter(
                or_(Trip.class_id.in_(mine), TripAssignment.class_id.in_(mine))
            )
        return query.distinct()

    def list(self, status_filter: str | None = "active") -> list[Trip]:
        ensure_manager(self.user)
        query = self._query()
        if status_filter in ("active", "inactive"):
            query = query.filter(Trip.status == status_filter)
        return query.order_by(Trip.created_at.desc(), Trip.id.desc()).all()

    def get(self, trip_id: int) -> Trip:
        ensure_manager(self.user)
        trip = self._query().filter(Trip.id == trip_id).first()
        if trip is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="رحلة الخدام غير موجودة.",
            )
        return trip

    def create(self, data: ServantTripCreate) -> Trip:
        ensure_manager(self.user)
        class_ids = list(dict.fromkeys(data.class_ids or []))
        if not class_ids:
            scoped = my_class_ids(self.db, self.user)
            if scoped is None:
                churches = getattr(self.user, "selected_church_id", None)
                churches = churches or self.user.church_id
                if churches is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="اختر كنيسة أو أرسل class_ids لإنشاء رحلة الخدام.",
                    )
                classes = self.db.query(SchoolClass.id)
                classes = classes.filter(SchoolClass.church_id == churches)
                class_ids = [row[0] for row in classes.order_by(SchoolClass.id)]
            else:
                class_ids = scoped
        if not class_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="يجب ربط رحلة الخدام بفصل واحد على الأقل.",
            )
        primary_class_id = class_ids[0]
        trip_data = TripCreate(
            name=data.name,
            cost=data.cost,
            class_id=primary_class_id,
            class_ids=class_ids,
            target_type="teacher",
            created_at=data.created_at,
            status=data.status,
        )
        trip = TripService(self.db, self.user).create(trip_data)
        return trip

    def update(self, trip_id: int, data: ServantTripUpdate) -> Trip:
        trip = self.get(trip_id)
        update_data = TripUpdate(
            name=data.name,
            cost=data.cost,
            class_id=None,
            class_ids=data.class_ids,
            target_type="teacher",
            created_at=data.created_at,
            status=data.status,
        )
        return TripService(self.db, self.user).update(trip_id, update_data)

    def delete(self, trip_id: int) -> None:
        self.get(trip_id)
        TripService(self.db, self.user).delete(trip_id)


class ServantTripSubscriptionService(BaseService):
    """Compatibility API for servant ledger rows in the unified subscriptions table."""

    def _require_manager(self) -> None:
        ensure_manager(self.user)

    def _trip(self, trip_id: int) -> Trip:
        return ServantTripService(self.db, self.user).get(trip_id)

    def _query(self) -> Query:
        return (
            scope_church(
                self.db.query(Subscription), Subscription, self.user
            )
            .join(Trip, Subscription.trip_id == Trip.id)
            .filter(
                or_(
                    Trip.target_type == "teacher",
                    Trip.assignments.any(TripAssignment.target_type == "teacher"),
                )
            )
        )

    def _with_names(self, query: Query) -> Query:
        return query.options(
            joinedload(Subscription.boy_assignment).joinedload(
                UserAssignment.person
            ),
            joinedload(Subscription.trip),
            joinedload(Subscription.creator).joinedload(User.teacher),
        )

    def list(self) -> list[dict]:
        self._require_manager()
        rows = self._with_names(self._query()).order_by(
            Subscription.created_at.desc(), Subscription.id.desc()
        ).all()
        return [self._response(row) for row in rows]

    def get_for_trip(self, trip_id: int) -> list[dict]:
        self._trip(trip_id)
        rows = self._with_names(self._query()).filter(
            Subscription.trip_id == trip_id
        ).order_by(Subscription.created_at.desc(), Subscription.id.desc()).all()
        return [self._response(row) for row in rows]

    def create(self, data: ServantTripSubscriptionCreate) -> dict:
        self._require_manager()
        trip = self._trip(data.trip_id)
        row = SubscriptionService(self.db, self.user).create(
            SubscriptionCreate(
                teacher_id=data.teacher_id,
                trip_id=trip.id,
                type=data.type,
                value=data.value,
                note=data.note,
                date=data.date,
                created_at=data.created_at,
            )
        )
        return self._response(row, teacher_id=data.teacher_id)

    def update(
        self, subscription_id: int, data: ServantTripSubscriptionUpdate
    ) -> dict:
        self._require_manager()
        row = self._query().filter(Subscription.id == subscription_id).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="اشتراك الخادم في الرحلة غير موجود.",
            )
        updated = SubscriptionService(self.db, self.user).update(
            subscription_id,
            SubscriptionUpdate(
                type=data.type,
                value=data.value,
                note=data.note,
                date=data.date,
                created_at=data.created_at,
            ),
        )
        return self._response(updated)

    def delete(self, subscription_id: int) -> None:
        self._require_manager()
        row = self._query().filter(Subscription.id == subscription_id).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="اشتراك الخادم في الرحلة غير موجود.",
            )
        SubscriptionService(self.db, self.user).delete(subscription_id)

    def get_totals(self, trip_id: int) -> list[ServantTripTotal]:
        return [
            ServantTripTotal(
                teacher_id=row.teacher_id,
                teacher_name=row.teacher_name,
                total_paid=row.total_paid,
            )
            for row in self._summaries(trip_id)
            if row.total_paid > 0
        ]

    def get_trip_summary(self, trip_id: int) -> list[ServantTripSummary]:
        return self._summaries(trip_id)

    def get_servant_summary(
        self, trip_id: int, teacher_id: int
    ) -> ServantTripSummary:
        trip = self._trip(trip_id)
        assignment_ids = assignment_ids_for_teachers(
            self.db, [teacher_id], role_name="TEACHER"
        )
        for assignment_id in assignment_ids:
            assignment = self.db.get(UserAssignment, assignment_id)
            if (
                assignment is not None
                and assignment.church_id == trip.church_id
                and assignment.class_id in (trip.class_ids or [trip.class_id])
            ):
                return self._summary(trip, assignment, teacher_id)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="الخادم غير موجود في نطاق الرحلة.",
        )

    def _summaries(self, trip_id: int) -> list[ServantTripSummary]:
        trip = self._trip(trip_id)
        class_ids = trip.class_ids or [trip.class_id]
        rows = (
            self.db.query(UserAssignment)
            .join(UserAssignment.role)
            .filter(
                UserAssignment.church_id == trip.church_id,
                UserAssignment.class_id.in_(class_ids),
                UserAssignment.role.has(name="TEACHER"),
                UserAssignment.is_active.isnot(False),
            )
            .order_by(UserAssignment.id)
            .all()
        )
        person_to_teacher = teacher_ids_for_persons(
            self.db, [row.person_id for row in rows]
        )
        summaries = []
        for assignment in rows:
            teacher_id = person_to_teacher.get(assignment.person_id)
            if teacher_id is not None:
                summaries.append(self._summary(trip, assignment, teacher_id))
        return summaries

    def _summary(
        self, trip: Trip, assignment: UserAssignment, teacher_id: int
    ) -> ServantTripSummary:
        teacher = get_or_404(self.db, Teacher, teacher_id, "Servant")
        subscriptions = (
            self.db.query(Subscription)
            .filter(
                Subscription.trip_id == trip.id,
                Subscription.boy_assignment_id == assignment.id,
            )
            .all()
        )
        charged = sum(
            row.value for row in subscriptions if row.type == SubscriptionTypeEnum.CHARGE
        )
        recovered = sum(
            row.value for row in subscriptions if row.type == SubscriptionTypeEnum.RECOVER
        )
        total_paid = charged - recovered
        return ServantTripSummary(
            teacher_id=teacher.id,
            teacher_name=teacher.teacher_name,
            trip_id=trip.id,
            trip_name=trip.name,
            trip_cost=trip.cost,
            total_charged=charged,
            total_recovered=recovered,
            total_paid=total_paid,
            remaining=trip.cost - total_paid,
            registered=any(
                row.type == SubscriptionTypeEnum.CHARGE for row in subscriptions
            ),
        )

    def _response(
        self, row: Subscription, teacher_id: int | None = None
    ) -> dict:
        if teacher_id is None and row.boy_assignment is not None:
            matches = teacher_ids_for_persons(
                self.db, [row.boy_assignment.person_id]
            )
            teacher_id = matches.get(row.boy_assignment.person_id)
        teacher = self.db.get(Teacher, teacher_id) if teacher_id is not None else None
        return {
            "id": row.id,
            "teacher_id": teacher_id,
            "teacher_name": teacher.teacher_name if teacher is not None else row.teacher_name,
            "trip_id": row.trip_id,
            "trip_name": row.trip.name if row.trip is not None else None,
            "type": row.type,
            "value": row.value,
            "created_at": row.created_at,
            "created_by": row.created_by,
            "created_by_name": row.created_by_name,
            "note": row.note,
        }
