"""حضور الأولاد في يوم الرحلة وتوزيعهم على الخدام.

صف واحد لكل (رحلة، ولد): ``attend_flag`` بيقول حضر ولا لا، و``teacher_id``
بيقول مين الخادم المسئول عنه في الرحلة دي. الفصل مش مخزن هنا - بناخده من
الرحلة نفسها (``trip.class_id``) بعد ما نتأكد إن الرحلة من كنيستنا وفصولنا.
"""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Query, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    apply_update,
    assignment_ids_for_boys,
    assignment_ids_for_teachers,
    commit,
    ensure_boy_access,
    ensure_my_church,
    ensure_roles,
    get_or_404,
    my_class_ids,
    person_id_for_user,
    scope_church,
    teacher_ids_for_persons,
)
from app.features.boy.models.boy import Boy
from app.models.enums import RoleEnum
from app.features.teacher.models.teacher import Teacher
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
from app.features.role.models.role import Role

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
        """كل الصفوف اللي الدخول ده يقدر يشوفها (كنيسة أولاً، ثم فصل الرحلة)."""
        q = scope_church(
            self.db.query(TripAttendance), TripAttendance, self.user
        ).join(Trip, TripAttendance.trip_id == Trip.id).outerjoin(
            TripAssignment, TripAssignment.trip_id == Trip.id
        )
        if self.user.role == RoleEnum.USER:
            person_id = person_id_for_user(self.db, self.user)
            return q.filter(
                (TripAttendance.boy_id == self.user.boy_id)
                | (
                    TripAttendance.boy_assignment.has(
                        person_id=person_id
                    )
                )
            )
        mine = my_class_ids(self.db, self.user)
        if mine is not None:
            q = q.filter(
                (Trip.class_id.in_(mine)) | (TripAssignment.class_id.in_(mine))
            )
        return q.distinct()

    @staticmethod
    def _with_names(query: Query) -> Query:
        """Eager-load الولد والخادم والرحلة عشان أسماء الرد من غير استعلامات زيادة."""
        return query.options(
            joinedload(TripAttendance.boy),
            joinedload(TripAttendance.teacher),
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
        """كشف الرحلة: كل أولاد فصل الرحلة + علامة الحضور + الخادم المسئول.

        بنعرض كل أولاد الفصل (زي ملخص الاشتراكات) حتى اللي لسه مفيش صف له،
        عشان الخادم يشوف الكشف كامل ويقدر يوزّع ويعلّم من شاشة واحدة.
        """
        trip = self._trip(trip_id)
        target_type = trip.target_type or "boy"
        target_classes = self._target_class_ids(trip)
        rows = self.db.query(TripAttendance).filter(
            TripAttendance.trip_id == trip_id
        ).all()
        by_assignment = {
            row.boy_assignment_id: row
            for row in rows
            if row.boy_assignment_id is not None
        }
        by_boy_id = {row.boy_id: row for row in rows if row.boy_id is not None}
        sheet_rows: list[TripSheetRow] = []
        if target_type == "teacher":
            assignments = (
                self.db.query(UserAssignment)
                .filter(
                    UserAssignment.church_id == trip.church_id,
                    UserAssignment.class_id.in_(target_classes),
                    UserAssignment.is_active.isnot(False),
                    UserAssignment.role.has(name="TEACHER"),
                )
                .order_by(UserAssignment.class_id, UserAssignment.id)
                .all()
            )
            teacher_ids = teacher_ids_for_persons(
                self.db, [assignment.person_id for assignment in assignments]
            )
            for assignment in assignments:
                teacher_id = teacher_ids.get(assignment.person_id)
                teacher = self.db.get(Teacher, teacher_id) if teacher_id else None
                if teacher is None:
                    continue
                if (
                    self.user.role == RoleEnum.TEACHER
                    and teacher.id != self.user.teacher_id
                ):
                    continue
                row = by_assignment.get(assignment.id)
                sheet_rows.append(
                    TripSheetRow(
                        teacher_id=teacher.id,
                        person_id=teacher.id,
                        person_name=teacher.teacher_name,
                        assignment_id=assignment.id,
                        attend_flag=row.attend_flag if row is not None else False,
                        phone=teacher.phone,
                    )
                )
        else:
            boys_query = self.db.query(Boy).filter(
                Boy.church_id == trip.church_id,
                Boy.class_id.in_(target_classes),
            )
            if self.user.role == RoleEnum.USER:
                boys_query = boys_query.filter(Boy.id == self.user.boy_id)
            boys = boys_query.order_by(Boy.boy_name).all()
            for boy in boys:
                assignment_ids = assignment_ids_for_boys(
                    self.db, [boy.id], boy.class_id
                )
                assignment_id = assignment_ids[0] if assignment_ids else None
                row = by_assignment.get(assignment_id) or by_boy_id.get(boy.id)
                sheet_rows.append(
                    TripSheetRow(
                        boy_id=boy.id,
                        boy_name=boy.boy_name,
                        person_id=boy.id,
                        person_name=boy.boy_name,
                        assignment_id=assignment_id,
                        teacher_id=row.teacher_id if row is not None else None,
                        teacher_name=(
                            row.teacher_name if row is not None else None
                        ),
                        attend_flag=row.attend_flag if row is not None else False,
                        phone=boy.phone,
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
        """حفظ علامات الحضور لكل الأولاد في عملية واحدة (upsert لكل ولد)."""
        self._require_writer()
        trip = self._trip(trip_id)
        result = []
        for item in data.items:
            assignment, boy_id = self._target_assignment(
                trip,
                boy_id=item.boy_id,
                teacher_id=item.teacher_id,
                assignment_id=item.boy_assignment_id,
            )
            result.append(
                self._save_assignment(
                    trip, assignment, boy_id, attend_flag=item.attend_flag
                )
            )
        commit(self.db, f"Trip attendance save trip={trip_id} rows={len(result)}")
        return result

    def assign(self, trip_id: int, teacher_id: int, boy_ids: list[int]) -> dict:
        """توزيع مجموعة أولاد على خادم واحد داخل الرحلة."""
        self._require_writer()
        trip = self._trip(trip_id)
        if (trip.target_type or "boy") != "boy":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="توزيع الأولاد على الخدام متاح لرحلات الأولاد فقط.",
            )
        servant = get_or_404(self.db, Teacher, teacher_id, "Servant")
        teacher_assignment_id = self._ensure_teacher(trip, servant)

        assigned = 0
        for boy_id in dict.fromkeys(boy_ids):  # de-dupe, keep order
            boy = self._boy_for_trip(trip, boy_id)
            row = self._save(trip, boy.id)
            row.teacher_id = servant.id
            row.teacher_assignment_id = teacher_assignment_id
            assigned += 1

        commit(
            self.db,
            f"Trip attendance assign trip={trip.id} servant={servant.id} boys={assigned}",
        )
        return {
            "trip_id": trip.id,
            "teacher_id": servant.id,
            "teacher_name": servant.teacher_name,
            "assigned": assigned,
        }

    def unassign(self, trip_id: int, boy_ids: list[int]) -> dict:
        """إلغاء توزيع أولاد داخل الرحلة (من غير مسح الصف أو علامة الحضور)."""
        self._require_writer()
        trip = self._trip(trip_id)
        removed = 0
        for boy_id in dict.fromkeys(boy_ids):
            row = (
                self.db.query(TripAttendance)
                .filter(
                    TripAttendance.trip_id == trip.id,
                    TripAttendance.boy_id == boy_id,
                    TripAttendance.church_id == trip.church_id,
                )
                .first()
            )
            if row is not None:
                row.teacher_id = None
                row.teacher_assignment_id = None
                removed += 1
        commit(self.db, f"Trip attendance unassign trip={trip.id} rows={removed}")
        return {"trip_id": trip.id, "removed": removed}

    def update(self, row_id: int, data: TripAttendanceUpdate) -> TripAttendance:
        self._require_writer()
        row = self.get(row_id)
        if data.teacher_id is not None:
            trip = get_or_404(self.db, Trip, row.trip_id, "Trip")
            row.teacher_assignment_id = self._ensure_teacher(
                trip, get_or_404(self.db, Teacher, data.teacher_id, "Servant")
            )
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

    def _trip(self, trip_id: int) -> Trip:
        trip = get_or_404(self.db, Trip, trip_id, "Trip")
        # الكنيسة أولاً: أي class_id من tenant تاني يُرفض هنا قبل أي حاجة.
        ensure_my_church(self.db, self.user, trip.church_id)
        mine = my_class_ids(self.db, self.user)
        target_classes = self._target_class_ids(trip)
        if mine is not None and not set(target_classes).intersection(mine):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="لديك صلاحية فقط على رحلات فصولك.",
            )
        return trip

    def _boy_for_trip(self, trip: Trip, boy_id: int) -> Boy:
        boy = get_or_404(self.db, Boy, boy_id, "Boy")
        ensure_boy_access(self.db, self.user, boy)
        if (
            boy.church_id != trip.church_id
            or boy.class_id not in self._target_class_ids(trip)
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"الولد '{boy.boy_name}' ليس من الفصول المستهدفة للرحلة.",
            )
        return boy

    def _ensure_teacher(self, trip: Trip, servant: Teacher) -> int:
        assignment_ids = assignment_ids_for_teachers(
            self.db, [servant.id], role_name="TEACHER"
        )
        assignments = [
            self.db.get(UserAssignment, assignment_id)
            for assignment_id in assignment_ids
        ]
        assignment = next(
            (
                row
                for row in assignments
                if row is not None
                and row.church_id == trip.church_id
                and row.class_id in self._target_class_ids(trip)
                and row.is_active is not False
            ),
            None,
        )
        if assignment is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"الخادم '{servant.teacher_name}' ليس لديه assignment في الرحلة.",
            )
        self.ensure_class(assignment.class_id)
        return assignment.id

    def _target_class_ids(self, trip: Trip) -> list[int]:
        assignments = (
            self.db.query(TripAssignment.class_id)
            .filter(
                TripAssignment.trip_id == trip.id,
                TripAssignment.target_type == (trip.target_type or "boy"),
            )
            .all()
        )
        return [row[0] for row in assignments] or [trip.class_id]

    def _target_assignment(
        self,
        trip: Trip,
        *,
        boy_id: int | None,
        teacher_id: int | None,
        assignment_id: int | None,
    ) -> tuple[UserAssignment, int | None]:
        target_type = trip.target_type or "boy"
        if assignment_id is not None:
            assignment = get_or_404(
                self.db, UserAssignment, assignment_id, "Person assignment"
            )
            legacy_boy_id = boy_id
            if target_type == "teacher" and teacher_id is not None:
                teacher_assignment_ids = assignment_ids_for_teachers(
                    self.db, [teacher_id], role_name="TEACHER"
                )
                if assignment.id not in teacher_assignment_ids:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="الـ assignment لا يخص الخادم المحدد.",
                    )
            elif boy_id is not None:
                boy_assignment_ids = assignment_ids_for_boys(
                    self.db, [boy_id], role_name="BOY"
                )
                if assignment.id not in boy_assignment_ids:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="الـ assignment لا يخص الولد المحدد.",
                    )
        elif target_type == "teacher":
            if teacher_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="يجب تحديد الخادم المستهدف في رحلة الخدام.",
                )
            teacher = get_or_404(self.db, Teacher, teacher_id, "Servant")
            if teacher.church_id != trip.church_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="الخادم والرحلة يجب أن يكونا في نفس الكنيسة.",
                )
            ids = assignment_ids_for_teachers(
                self.db, [teacher.id], role_name="TEACHER"
            )
            assignment = None
            for value in ids:
                candidate = self.db.get(UserAssignment, value)
                if (
                    candidate is not None
                    and candidate.class_id in self._target_class_ids(trip)
                ):
                    assignment = candidate
                    break
            legacy_boy_id = None
        else:
            if boy_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="يجب تحديد الولد المستهدف في رحلة الأولاد.",
                )
            boy = self._boy_for_trip(trip, boy_id)
            ids = assignment_ids_for_boys(
                self.db, [boy.id], boy.class_id, role_name="BOY"
            )
            assignment = self.db.get(UserAssignment, ids[0]) if ids else None
            legacy_boy_id = boy.id

        if (
            assignment is None
            or assignment.church_id != trip.church_id
            or assignment.class_id not in self._target_class_ids(trip)
            or assignment.is_active is False
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الـ assignment غير نشط أو غير مخصص للرحلة.",
            )
        role = self.db.get(Role, assignment.role_id) if assignment.role_id else None
        if role is None or role.name != ("TEACHER" if target_type == "teacher" else "BOY"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="دور الـ assignment لا يطابق نوع الرحلة.",
            )
        self.ensure_class(assignment.class_id)
        return assignment, legacy_boy_id

    def _save(
        self, trip: Trip, boy_id: int, *, attend_flag: bool | None = None
    ) -> TripAttendance:
        assignment, resolved_boy_id = self._target_assignment(
            trip,
            boy_id=boy_id,
            teacher_id=None,
            assignment_id=None,
        )
        return self._save_assignment(
            trip, assignment, resolved_boy_id, attend_flag=attend_flag
        )

    def _save_assignment(
        self,
        trip: Trip,
        assignment: UserAssignment,
        boy_id: int | None,
        *,
        attend_flag: bool | None = None,
    ) -> TripAttendance:
        query = self.db.query(TripAttendance).filter(
            TripAttendance.trip_id == trip.id
        )
        if boy_id is None:
            query = query.filter(
                TripAttendance.boy_assignment_id == assignment.id
            )
        else:
            query = query.filter(
                or_(
                    TripAttendance.boy_assignment_id == assignment.id,
                    TripAttendance.boy_id == boy_id,
                )
            )
        row = query.first()
        if row is None:
            row = TripAttendance(
                church_id=assignment.church_id,
                trip_id=trip.id,
                boy_id=boy_id,
                boy_assignment_id=assignment.id,
                attend_flag=bool(attend_flag),
            )
            self.db.add(row)
        else:
            row.boy_id = boy_id
        if attend_flag is not None:
            row.attend_flag = bool(attend_flag)
        return row
