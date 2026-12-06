"""حضور الرحلة وتوزيع الأولاد على الخدام.

صف واحد لكل (رحلة، assignment): ``boy_assignment_id`` هو المشارك (ولد في رحلة
الأولاد، خادم في رحلة الخدام)، و``teacher_assignment_id`` الخادم المسئول عنه.
كل الـ ids في الـ API هي ``user_assigns.id``.
"""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    PARTICIPANT_ASSIGNMENT_ROLES,
    SERVANT_ASSIGNMENT_ROLES,
    apply_update,
    commit,
    ensure_boy_access,
    ensure_my_church,
    ensure_roles,
    get_or_404,
    is_only_boy,
    my_class_ids,
    resolve_assignment,
    scope_church,
)
from app.features.trip.models.trip import Trip
from app.features.trip.models.trip_assignment import TripAssignment
from app.features.trip_attendance.models.trip_attendance import TripAttendance
from app.features.trip_attendance.schemas.trip_attendance import (
    TripAttendanceBulkCreate,
    TripAttendanceUpdate,
    TripSheetResponse,
    TripSheetRow,
)
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum

#: الأمناء والخدام فقط اللي بيكتبوا في كشف الرحلة؛ الولد بيقرأ صفه فقط.
_WRITERS = (
    RoleEnum.SUPER_ADMIN,
    RoleEnum.ABONA,
    RoleEnum.GENERAL_ADMIN,
    RoleEnum.ADMIN,
    RoleEnum.TEACHER,
)


class TripAttendanceService(BaseService):
    """read : صاحب المنصة كل | أبونا كنيسته | أمين فصوله | خادم فصله | ولد صفه فقط
    write: الأمناء والخدام بنفس النطاق، والولد ممنوع تمامًا.
    """

    # --------------------------------------------------------------- queries
    def query(self) -> Query:
        q = (
            scope_church(self.db.query(TripAttendance), TripAttendance, self.user)
            .join(Trip, TripAttendance.trip_id == Trip.id)
            .outerjoin(TripAssignment, TripAssignment.trip_id == Trip.id)
        )
        if is_only_boy(self.user):
            return q.filter(
                TripAttendance.boy_assignment.has(person_id=self.user.person_id)
            ).distinct()
        mine = my_class_ids(self.db, self.user)
        if mine is not None:
            q = q.filter(
                Trip.class_id.in_(mine or [-1])
                | TripAssignment.class_id.in_(mine or [-1])
            )
        return q.distinct()

    @staticmethod
    def _with_names(query: Query) -> Query:
        return query.options(
            joinedload(TripAttendance.boy_assignment).joinedload(
                UserAssignment.person
            ),
            joinedload(TripAttendance.teacher_assignment).joinedload(
                UserAssignment.person
            ),
            joinedload(TripAttendance.trip),
        )

    # ------------------------------------------------------------------ read
    def list(self, trip_id: int | None = None) -> list[TripAttendance]:
        q = self._with_names(self.query())
        if trip_id is not None:
            q = q.filter(TripAttendance.trip_id == trip_id)
        return q.order_by(TripAttendance.id.desc()).all()

    def get(self, row_id: int) -> TripAttendance:
        row = self._with_names(self.query()).filter(TripAttendance.id == row_id).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="سطر حضور الرحلة غير موجود.",
            )
        return row

    def sheet(self, trip_id: int) -> TripSheetResponse:
        """كشف الرحلة: كل المستهدفين (أولاد أو خدام) + الحضور + الخادم المسئول."""
        trip = self._trip(trip_id)
        target_type = trip.target_type or "boy"
        roles = (
            SERVANT_ASSIGNMENT_ROLES
            if target_type == "teacher"
            else PARTICIPANT_ASSIGNMENT_ROLES
        )
        rows = (
            self._with_names(self.db.query(TripAttendance))
            .filter(TripAttendance.trip_id == trip_id)
            .all()
        )
        by_assignment = {r.boy_assignment_id: r for r in rows}

        query = (
            self.db.query(UserAssignment)
            .options(joinedload(UserAssignment.person))
            .filter(
                UserAssignment.church_id == trip.church_id,
                UserAssignment.class_id.in_(self._target_class_ids(trip)),
                UserAssignment.is_active.is_(True),
                UserAssignment.role.has(Role_name_in(roles)),
            )
        )
        if is_only_boy(self.user):
            query = query.filter(UserAssignment.person_id == self.user.person_id)
        elif target_type == "teacher" and not self._sees_all_servants():
            query = query.filter(UserAssignment.person_id == self.user.person_id)
        assignments = query.order_by(UserAssignment.class_id, UserAssignment.id).all()

        sheet_rows: list[TripSheetRow] = []
        for a in assignments:
            row = by_assignment.get(a.id)
            teacher_a = row.teacher_assignment if row is not None else None
            sheet_rows.append(
                TripSheetRow(
                    boy_id=a.id if target_type == "boy" else None,
                    boy_name=a.person.full_name if target_type == "boy" else None,
                    teacher_id=(
                        a.id
                        if target_type == "teacher"
                        else (teacher_a.id if teacher_a is not None else None)
                    ),
                    teacher_name=(
                        None
                        if target_type == "teacher"
                        else (teacher_a.person.full_name if teacher_a is not None else None)
                    ),
                    person_id=a.id,
                    person_name=a.person.full_name,
                    assignment_id=a.id,
                    attend_flag=row.attend_flag if row is not None else False,
                    phone=a.person.phone,
                )
            )
        return TripSheetResponse(
            trip_id=trip.id,
            trip_name=trip.name,
            class_id=trip.class_id,
            target_type=target_type,
            total=len(sheet_rows),
            attended=sum(1 for item in sheet_rows if item.attend_flag),
            rows=sheet_rows,
        )

    # ----------------------------------------------------------------- write
    def save_attendance(
        self, trip_id: int, data: TripAttendanceBulkCreate
    ) -> list[TripAttendance]:
        """حفظ علامات الحضور في عملية واحدة (upsert لكل assignment)."""
        self._require_writer()
        trip = self._trip(trip_id)
        result = []
        for item in data.items:
            assignment = self._participant(trip, item.boy_assignment_id)
            result.append(
                self._upsert(trip, assignment, attend_flag=item.attend_flag)
            )
        commit(self.db, f"Trip attendance save trip={trip_id} rows={len(result)}")
        return result

    def assign(
        self, trip_id: int, teacher_assignment_id: int, boy_assignment_ids: list[int]
    ) -> dict:
        """توزيع مجموعة أولاد على خادم واحد داخل الرحلة."""
        self._require_writer()
        trip = self._trip(trip_id)
        if (trip.target_type or "boy") != "boy":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="توزيع الأولاد على الخدام متاح لرحلات الأولاد فقط.",
            )
        servant = self._servant(trip, teacher_assignment_id)
        assigned = 0
        for boy_a_id in dict.fromkeys(boy_assignment_ids):
            boy = self._participant(trip, boy_a_id)
            row = self._upsert(trip, boy)
            row.teacher_assignment_id = servant.id
            assigned += 1
        commit(
            self.db,
            f"Trip attendance assign trip={trip.id} servant={servant.id} boys={assigned}",
        )
        return {
            "trip_id": trip.id,
            "teacher_id": servant.id,
            "teacher_name": servant.person.full_name,
            "assigned": assigned,
        }

    def unassign(self, trip_id: int, boy_assignment_ids: list[int]) -> dict:
        """إلغاء التوزيع (من غير مسح الصف أو علامة الحضور)."""
        self._require_writer()
        trip = self._trip(trip_id)
        removed = 0
        for boy_a_id in dict.fromkeys(boy_assignment_ids):
            row = (
                self.db.query(TripAttendance)
                .filter(
                    TripAttendance.trip_id == trip.id,
                    TripAttendance.boy_assignment_id == boy_a_id,
                    TripAttendance.church_id == trip.church_id,
                )
                .first()
            )
            if row is not None:
                row.teacher_assignment_id = None
                removed += 1
        commit(self.db, f"Trip attendance unassign trip={trip.id} rows={removed}")
        return {"trip_id": trip.id, "removed": removed}

    def update(self, row_id: int, data: TripAttendanceUpdate) -> TripAttendance:
        self._require_writer()
        row = self.get(row_id)
        trip = get_or_404(self.db, Trip, row.trip_id, "Trip")
        if data.teacher_assignment_id is not None:
            self._servant(trip, data.teacher_assignment_id)
        apply_update(row, data)
        commit(self.db, f"Trip attendance update id={row_id}")
        return row

    def delete(self, row_id: int) -> None:
        self._require_writer()
        row = self.get(row_id)
        self.db.delete(row)
        commit(self.db, f"Trip attendance delete id={row_id}")

    # -------------------------------------------------------------- internals
    def _require_writer(self) -> None:
        ensure_roles(self.user, *_WRITERS)

    def _sees_all_servants(self) -> bool:
        from app.core.data.common import is_manager

        return is_manager(self.user)

    def _trip(self, trip_id: int) -> Trip:
        trip = get_or_404(self.db, Trip, trip_id, "Trip")
        ensure_my_church(self.db, self.user, trip.church_id)
        mine = my_class_ids(self.db, self.user)
        if mine is not None and not set(self._target_class_ids(trip)).intersection(mine):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="لديك صلاحية فقط على رحلات فصولك.",
            )
        if (trip.target_type or "boy") == "teacher" and not self._sees_all_servants():
            # رحلة الخدام: الخادم العادي يرى صفه فقط (في sheet)، ولا يكتب
            pass
        return trip

    def _target_class_ids(self, trip: Trip) -> list[int]:
        rows = (
            self.db.query(TripAssignment.class_id)
            .filter(
                TripAssignment.trip_id == trip.id,
                TripAssignment.target_type == (trip.target_type or "boy"),
            )
            .all()
        )
        return [r[0] for r in rows] or [trip.class_id]

    def _participant(self, trip: Trip, assignment_id: int) -> UserAssignment:
        """BOY assignment (رحلة أولاد) أو خادم (رحلة خدام) من فصول الرحلة."""
        target_type = trip.target_type or "boy"
        assignment = resolve_assignment(
            self.db,
            assignment_id,
            church_id=trip.church_id,
            allowed_roles=(
                SERVANT_ASSIGNMENT_ROLES
                if target_type == "teacher"
                else PARTICIPANT_ASSIGNMENT_ROLES
            ),
            require_active=True,
            require_class=True,
            label="Participant assignment",
        )
        if assignment.class_id not in self._target_class_ids(trip):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="المستهدف ليس من الفصول المستهدفة للرحلة.",
            )
        if target_type == "boy":
            ensure_boy_access(self.db, self.user, assignment)
        return assignment

    def _servant(self, trip: Trip, assignment_id: int) -> UserAssignment:
        assignment = resolve_assignment(
            self.db,
            assignment_id,
            church_id=trip.church_id,
            allowed_roles=SERVANT_ASSIGNMENT_ROLES,
            require_active=True,
            label="Servant assignment",
        )
        return assignment

    def _upsert(
        self, trip: Trip, assignment: UserAssignment, *, attend_flag: bool | None = None
    ) -> TripAttendance:
        row = (
            self.db.query(TripAttendance)
            .filter(
                TripAttendance.trip_id == trip.id,
                TripAttendance.boy_assignment_id == assignment.id,
            )
            .first()
        )
        if row is None:
            row = TripAttendance(
                church_id=trip.church_id,
                trip_id=trip.id,
                boy_assignment_id=assignment.id,
                attend_flag=bool(attend_flag),
            )
            self.db.add(row)
        elif attend_flag is not None:
            row.attend_flag = bool(attend_flag)
        return row