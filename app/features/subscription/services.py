"""اشتراكات الأولاد في الرحلات: مصروف واسترداد لكل ولد في كل رحلة."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    apply_update,
    assignment_ids_for_boys,
    assignment_ids_for_teachers,
    commit,
    ensure_boy_access,
    ensure_my_church,
    my_class_ids,
    person_id_for_user,
    scope_church,
)

from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.models.enums import RoleEnum, SubscriptionTypeEnum
from app.features.subscription.models.subscription import Subscription
from app.features.trip.models.trip import Trip
from app.features.trip.models.trip_assignment import TripAssignment
from app.features.promotion.services import ensure_current_service_year
from app.features.wallet.services import wallet_credit, wallet_debit
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.subscription.schemas.subscription import (
    BoyTripSummary,
    BoyTripTotal,
    SubscriptionCreate,
    SubscriptionUpdate,
)


class SubscriptionService(BaseService):
    """إدارة اشتراكات الأولاد في الرحلات.

    الصلاحيات:
      - USER (ولد):penas اشتراكاته هو فقط (boy_id == user.boy_id).
      - TEACHER / ADMIN: اشتراكات أولاد فصله فقط.
      - GENERAL_ADMIN: اشتراكات أولاد فصوله.
      - SUPER_ADMIN: كل الولد في كل الفصول.
    """

    # ------------------------------------------------------------- read
    def query(self) -> Query:
        """اشتراكات الأشخاص المحددين عن طريق assignment."""
        q = scope_church(
            self.db.query(Subscription), Subscription, self.user
        ).join(
            UserAssignment, Subscription.boy_assignment_id == UserAssignment.id
        )
        # A boy login only ever reads his own payments, even inside his class.
        if self.user.role == RoleEnum.USER:
            person_id = person_id_for_user(self.db, self.user)
            return q.filter(UserAssignment.person_id == person_id)
        mine = my_class_ids(self.db, self.user)
        if mine is not None:
            q = q.filter(UserAssignment.class_id.in_(mine or [-1]))
        return q

    @staticmethod
    def _with_names(query: Query) -> Query:
        """Eager-load everything the response names (boy, trip, recorder)."""
        return query.options(
            joinedload(Subscription.boy_assignment).joinedload(
                UserAssignment.person
            ),
            joinedload(Subscription.teacher_assignment).joinedload(
                UserAssignment.person
            ),
            joinedload(Subscription.trip),
            joinedload(Subscription.creator),
        )

    def list(self) -> list[Subscription]:
        return (
            self._with_names(self.query())
            .order_by(Subscription.created_at.desc(), Subscription.id.desc())
            .all()
        )

    def get(self, sub_id: int) -> Subscription:
        sub = self._with_names(self.query()).filter(Subscription.id == sub_id).first()
        if sub is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الاشتراك غير موجود.",
            )
        return sub

    def get_for_trip(self, trip_id: int) -> list[Subscription]:
        """كل اشتراكات رحلة معينة ضمن نطاق رؤية الدخول."""
        return (
            self._with_names(self.query())
            .filter(Subscription.trip_id == trip_id)
            .order_by(Subscription.created_at.desc(), Subscription.id.desc())
            .all()
        )

    # ------------------------------------------------------------- write
    def create(self, data: SubscriptionCreate) -> Subscription:
        trip = self.db.get(Trip, data.trip_id)
        if trip is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الرحلة غير موجودة.",
            )
        ensure_my_church(self.db, self.user, trip.church_id)
        assignment = self._subject_assignment(data, trip)
        if assignment.church_id != trip.church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الشخص والرحلة يجب أن يكونا في نفس الكنيسة.",
            )
        self._ensure_trip_assignment(trip, assignment)
        ensure_my_church(self.db, self.user, assignment.church_id)
        if assignment.class_id is not None and not (
            self.user.role == RoleEnum.SUPER_ADMIN
            or assignment.class_id in (my_class_ids(self.db, self.user) or [])
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="لا يمكنك إدارة اشتراكات هذا الفصل.",
            )

        # ----------------------------- الصلاحيات: فقط سوبر أديمن، أديمن، خادم
        if self.user.role not in (RoleEnum.SUPER_ADMIN, RoleEnum.ABONA, RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.TEACHER):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="لا يمكنك إضافة اشتراكات. هذه العملية مقتصرة على الأمناء والخادم.",
            )

        # السوبر أديمن غير مقيد بفصل؛ الأديمن والخادم مقيدون بفصلهم فقط
        if self.user.role in (RoleEnum.ABONA, RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.TEACHER):
            if assignment.class_id not in (my_class_ids(self.db, self.user) or []):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="يمكنك إضافة اشتراكات لأولاد فصلك فقط.",
                )

        # ----------------------------- كشف التكرار (duplicate prevention)
        # لو نفس الولد + نفس الرحلة + نفس المبلغ تم تسجيله خلال الدقيقتين اللي فاتت → ممانش تكرار
        now = datetime.utcnow()
        created_at = data.created_at or now
        duplicate = (
            self.db.query(Subscription)
            .filter(
                Subscription.boy_assignment_id == assignment.id,
                Subscription.trip_id == data.trip_id,
                Subscription.value == data.value,
                Subscription.payment_type == data.payment_type,
                Subscription.created_at >= created_at - timedelta(minutes=2),
                Subscription.created_at <= created_at + timedelta(minutes=2),
            )
            .first()
        )
        if duplicate is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="تم تسجيل هذا الاشتراك مسبقاً لنفس الولد والرحلة والمبلغ خلال الدقيقتين اللي فاتت.",
            )

        # ----------------------------- validation قبل الحفظ
        # Get boy's summary to check balance
        boy_summary = self._assignment_summary(trip, assignment)

        is_tokens = data.payment_type == "tokens"
        if data.type == SubscriptionTypeEnum.CHARGE:
            # حالة الدفع: لا يُسمح بمبلغ أكبر من الباقي عليه
            if data.value > boy_summary.remaining:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"المبلغ أكبر من الباقي عليه ({boy_summary.remaining} جنيه).",
                )
        elif data.type == SubscriptionTypeEnum.RECOVER:
            # حالة السحب: لا يُسمح بسحب أكثر مما دفعه الولد مسبقاً (total_charged)
            if data.value > boy_summary.total_charged:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"لا يمكن سحب أكثر من المدفوع مسبقاً ({boy_summary.total_charged} جنيه).",
                )

        sub = Subscription(
            church_id=assignment.church_id,
            boy_assignment_id=assignment.id,
            teacher_assignment_id=self._actor_assignment(trip, assignment.class_id),
            trip_id=data.trip_id,
            type=SubscriptionTypeEnum(data.type),
            value=data.value,
            payment_type=data.payment_type,
            note=data.note,
            date=data.date or date.today(),
            created_at=created_at,
            created_by=self.user_id,
        )
        self.db.add(sub)
        self.db.flush()
        if is_tokens and data.type == SubscriptionTypeEnum.CHARGE and data.value > 0:
            year = ensure_current_service_year(self.db, assignment.church_id)
            wallet_debit(
                self.db,
                church_id=assignment.church_id,
                person_id=assignment.person_id,
                amount=data.value,
                kind="trip_payment",
                class_id=assignment.class_id,
                service_year_id=year.id,
                ref_type="subscription",
                ref_id=sub.id,
                note=f"اشتراك رحلة بالطايو: {trip.name}",
                created_by=self.user_id,
            )
        commit(
            self.db,
            f"Subscription create assignment={assignment.id} trip={data.trip_id}",
        )
        return self.get(sub.id)

    def update(self, sub_id: int, data: SubscriptionUpdate) -> Subscription:
        sub = self.get(sub_id)  # مقسّم على الفصول تلقائيًا

        assignment = sub.boy_assignment
        # ----------------------------- الصلاحيات: فقط سوبر أديمن، أديمن، خادم
        if self.user.role not in (RoleEnum.SUPER_ADMIN, RoleEnum.ABONA, RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.TEACHER):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="لا يمكنك تعديل اشتراكات. هذه العملية مقتصرة على الأمناء والخادم.",
            )

        # السوبر أديمن غير مقيد بفصل؛ الأديمن والخادم مقيدون بفصلهم فقط
        if self.user.role in (RoleEnum.ABONA, RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.TEACHER):
            if assignment is None or assignment.class_id not in (
                my_class_ids(self.db, self.user) or []
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="يمكنك تعديل اشتراكات أولاد فصلك فقط.",
                )

        apply_update(sub, data, skip=("payment_type",))
        if data.type is not None:
            sub.type = SubscriptionTypeEnum(data.type)
        commit(self.db, f"Subscription update id={sub_id}")
        return sub

    def delete(self, sub_id: int) -> None:
        sub = self.get(sub_id)  # مقسّم على الفصول تلقائيًا

        # ----------------------------- الصلاحيات: فقط سوبر أديمن، أديمن، خادم
        if self.user.role not in (RoleEnum.SUPER_ADMIN, RoleEnum.ABONA, RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.TEACHER):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="لا يمكنك حذف اشتراكات. هذه العملية مقتصرة على الأمناء والخادم.",
            )

        # السوبر أديمن غير مقيد بفصل؛ الأديمن والخادم مقيدون بفصلهم فقط
        if self.user.role in (RoleEnum.ABONA, RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.TEACHER):
            assignment = sub.boy_assignment
            if assignment is None or assignment.class_id not in (
                my_class_ids(self.db, self.user) or []
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="يمكنك حذف اشتراكات أولاد فصلك فقط.",
                )

        if (
            sub.payment_type == "tokens"
            and sub.type == SubscriptionTypeEnum.CHARGE
            and sub.value > 0
            and sub.boy_assignment is not None
        ):
            assignment = sub.boy_assignment
            year = ensure_current_service_year(self.db, sub.church_id)
            wallet_credit(
                self.db,
                church_id=sub.church_id,
                person_id=assignment.person_id,
                amount=sub.value,
                kind="refund",
                class_id=assignment.class_id,
                service_year_id=year.id,
                ref_type="subscription",
                ref_id=sub.id,
                note="استرجاع طايو اشتراك رحلة",
                created_by=self.user_id,
            )
        self.db.delete(sub)
        commit(self.db, f"Subscription delete id={sub_id}")

    def _subject_assignment(
        self, data: SubscriptionCreate, trip: Trip
    ) -> UserAssignment:
        supplied = [
            value
            for value in (data.boy_assignment_id, data.boy_id, data.teacher_id)
            if value is not None
        ]
        if len(supplied) != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Send exactly one of boy_assignment_id, boy_id, or teacher_id.",
            )

        # كل المعرّفات في الـ wire هي assignment ids (حتى boy_id القديم).
        assignment = self.db.get(UserAssignment, int(supplied[0]))
        if assignment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Assignment الشخص غير موجود.",
            )
        target_type = trip.target_type or "boy"

        role = self.db.get(Role, assignment.role_id) if assignment.role_id else None
        expected_role = "TEACHER" if target_type == "teacher" else "BOY"
        if role is None or role.name != expected_role:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"الـ assignment يجب أن يكون بدور {expected_role}.",
            )
        if assignment.class_id is None or assignment.is_active is False:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الـ assignment غير نشط أو غير مرتبط بفصل.",
            )
        return assignment

    def _ensure_trip_assignment(
        self, trip: Trip, assignment: UserAssignment
    ) -> None:
        target_type = trip.target_type or "boy"
        assigned = (
            self.db.query(TripAssignment.id)
            .filter(
                TripAssignment.trip_id == trip.id,
                TripAssignment.class_id == assignment.class_id,
                TripAssignment.target_type == target_type,
            )
            .first()
        )
        has_config = (
            self.db.query(TripAssignment.id)
            .filter(TripAssignment.trip_id == trip.id)
            .first()
        )
        if assigned is None and (
            has_config is not None or assignment.class_id not in self._trip_class_ids(trip)
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الرحلة غير مخصصة لهذا الفصل ونوع الشخص.",
            )

    def _trip_class_ids(self, trip: Trip) -> list[int]:
        assignments = (
            self.db.query(TripAssignment.class_id)
            .filter(
                TripAssignment.trip_id == trip.id,
                TripAssignment.target_type == (trip.target_type or "boy"),
            )
            .all()
        )
        return [row[0] for row in assignments] or [trip.class_id]

    def _actor_assignment(self, trip: Trip, class_id: int) -> int | None:
        """assignment اللي سجّل الحركة — ممكن يكون None لحسابات المكتب."""
        person_id = person_id_for_user(self.db, self.user)
        if person_id is None:
            return None
        candidates = (
            self.db.query(UserAssignment)
            .filter(
                UserAssignment.person_id == person_id,
                (UserAssignment.church_id == trip.church_id)
                | UserAssignment.church_id.is_(None),
                (UserAssignment.class_id == class_id)
                | UserAssignment.class_id.is_(None),
                UserAssignment.is_active.isnot(False),
            )
            .all()
        )
        candidates.sort(
            key=lambda row: (
                row.class_id != class_id,
                row.church_id is None,
                row.role_id is None,
                row.id,
            )
        )
        return candidates[0].id if candidates else None

    def _assignment_summary(
        self, trip: Trip, assignment: UserAssignment
    ) -> BoyTripSummary:
        rows = (
            self.db.query(Subscription)
            .filter(
                Subscription.trip_id == trip.id,
                Subscription.boy_assignment_id == assignment.id,
                Subscription.payment_type == "money",
            )
            .all()
        )
        charged = sum(
            row.value for row in rows if row.type == SubscriptionTypeEnum.CHARGE
        )
        recovered = sum(
            row.value for row in rows if row.type == SubscriptionTypeEnum.RECOVER
        )
        total_paid = charged - recovered
        person_name = (
            assignment.person.full_name if assignment.person is not None else "Person"
        )
        return BoyTripSummary(
            boy_id=assignment.id,
            boy_name=person_name,
            trip_id=trip.id,
            trip_name=trip.name,
            trip_cost=trip.cost,
            total_charged=charged,
            total_recovered=recovered,
            total_paid=total_paid,
            remaining=trip.cost - total_paid,
            registered=any(
                row.type == SubscriptionTypeEnum.CHARGE for row in rows
            ),
        )

    # ------------------------------------------------------------- report
    def _trip_boy_assignments(
        self, target_classes: list[int], target_type: str = "boy"
    ) -> list[UserAssignment]:
        """assignments المشاركين النشطين في فصول الرحلة (أولاد أو خدام)."""
        return (
            self.db.query(UserAssignment)
            .join(Role, Role.id == UserAssignment.role_id)
            .options(joinedload(UserAssignment.person))
            .filter(
                Role.name == ("TEACHER" if target_type == "teacher" else "BOY"),
                UserAssignment.class_id.in_(target_classes or [-1]),
                UserAssignment.is_active.isnot(False),
            )
            .order_by(UserAssignment.id)
            .all()
        )

    def _paid_totals(self, trip_id: int) -> dict[int, int]:
        """صافي المدفوع لكل assignment (مصروف ناقص استرداد)."""
        totals: dict[int, int] = {}
        for row in self.db.query(Subscription).filter(
            Subscription.trip_id == trip_id,
            Subscription.payment_type == "money",
        ):
            delta = row.value if row.type == SubscriptionTypeEnum.CHARGE else -row.value
            totals[row.boy_assignment_id] = totals.get(row.boy_assignment_id, 0) + delta
        return totals

    def get_boy_totals(self, trip_id: int) -> list[BoyTripTotal]:
        """مجموع ما دفعه كل ولد في رحلة (مصروف ناقص استرداد)."""
        trip = self.db.get(Trip, trip_id)
        if trip is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الرحلة غير موجودة.",
            )

        ensure_my_church(self.db, self.user, trip.church_id)
        mine = my_class_ids(self.db, self.user)
        target_classes = self._trip_class_ids(trip)
        if mine is not None and not set(target_classes).intersection(mine):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="يمكنك عرض totals فقط لرحلة فصلك.",
            )

        totals = self._paid_totals(trip_id)
        boys_in_class = self._trip_boy_assignments(
            target_classes, trip.target_type or "boy"
        )

        # رجّع فقط الأولاد اللي دفعوا فعلياً (مجموع أكبر من صفر)
        return [
            BoyTripTotal(
                boy_id=a.id,
                boy_name=a.person.full_name if a.person is not None else "",
                total_paid=totals.get(a.id, 0),
            )
            for a in boys_in_class
            if totals.get(a.id, 0) > 0
        ]

    # ------------------------------------------------------------- summary (report)
    def _boy_subs_summary(
        self, trip: Trip, boy: UserAssignment, subs: list[Subscription]
    ) -> BoyTripSummary:
        total_charged = 0
        total_recovered = 0
        registered = False
        for s in subs:
            if s.type == SubscriptionTypeEnum.CHARGE:
                # A charge of 0 is a reservation: he owes the whole cost later.
                registered = True
                total_charged += s.value
            else:
                total_recovered += s.value
        total_paid = total_charged - total_recovered
        remaining = trip.cost - total_paid
        return BoyTripSummary(
            boy_id=boy.id,
            boy_name=boy.person.full_name if boy.person is not None else "",
            trip_id=trip.id,
            trip_name=trip.name,
            trip_cost=trip.cost,
            total_charged=total_charged,
            total_recovered=total_recovered,
            total_paid=total_paid,
            remaining=remaining,
            registered=registered,
        )

    def get_trip_summary(self, trip_id: int) -> list[BoyTripSummary]:
        """ملخص كل أولاد الرحلة: ما دفعه كل ولد والباقي عليه."""
        trip = self.db.get(Trip, trip_id)
        if trip is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الرحلة غير موجودة.",
            )

        ensure_my_church(self.db, self.user, trip.church_id)
        mine = my_class_ids(self.db, self.user)
        target_classes = self._trip_class_ids(trip)
        if mine is not None and not set(target_classes).intersection(mine):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="يمكنك عرض ملخص فقط لرحلة فصلك.",
            )

        subs = (
            self.db.query(Subscription)
            .filter(
                Subscription.trip_id == trip_id,
                Subscription.payment_type == "money",
            )
            .all()
        )
        boys_in_class = self._trip_boy_assignments(
            target_classes, trip.target_type or "boy"
        )

        # group subs by assignment
        subs_by_boy: dict[int, list[Subscription]] = {}
        for s in subs:
            subs_by_boy.setdefault(s.boy_assignment_id, []).append(s)

        return [
            self._boy_subs_summary(trip, b, subs_by_boy.get(b.id, []))
            for b in boys_in_class
        ]

    def get_boy_trip_summary(self, trip_id: int, boy_id: int) -> BoyTripSummary:
        """ملخص ولد واحد في رحلة واحدة: دفع كام وباقي كام."""
        trip = self.db.get(Trip, trip_id)
        if trip is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الرحلة غير موجودة.",
            )
        boy = self.db.get(UserAssignment, boy_id)
        if boy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الولد غير موجود.",
            )

        ensure_my_church(self.db, self.user, trip.church_id)
        mine = my_class_ids(self.db, self.user)
        target_classes = self._trip_class_ids(trip)
        if mine is not None and boy.class_id not in mine:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="يمكنك عرض ملخص فقط لرحلة فصلك.",
            )

        # USER: يرى ملخصه هو فقط
        if self.user.role == RoleEnum.USER:
            if boy.person_id != person_id_for_user(self.db, self.user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="لا يمكنك عرض ملخص إلا لنفسك.",
                )
        elif self.user.role in (
            RoleEnum.TEACHER,
            RoleEnum.ADMIN,
            RoleEnum.GENERAL_ADMIN,
            RoleEnum.ABONA,
        ):
            if boy.class_id not in target_classes or boy.class_id not in mine:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="يمكنك عرض ملخص فقط لأولاد فصلك.",
                )

        subs = (
            self.db.query(Subscription)
            .filter(
                Subscription.trip_id == trip_id,
                Subscription.boy_assignment_id == boy_id,
                Subscription.payment_type == "money",
            )
            .all()
        )
        return self._boy_subs_summary(trip, boy, subs)

