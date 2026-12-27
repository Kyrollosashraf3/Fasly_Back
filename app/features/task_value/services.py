"""تسميعات الأولاد في المسابقات: مين سمّع، ومين سمّعله، وهل استلم الطايو."""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, Session, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    apply_update,
    assignment_ids_for_boys,
    assignment_ids_for_person,
    boy_ids_for_persons,
    commit,
    deny,
    ensure_my_church,
    ensure_my_class,
    get_or_404,
    person_id_for_user,
)
from app.models.enums import RoleEnum
from app.features.role.models.role import Role
from app.features.task.models.task import Task
from app.features.task_value.models.task_value import TaskValue
from app.features.task_value.schemas.task_value import (
    TaskValueCreate,
    TaskValueDuesBulk,
    TaskValueUpdate,
)
from app.features.user_assignment.models.user_assignment import UserAssignment


class TaskValueService(BaseService):
    """سطر واحد لكل تسميع: ``(task_id, boy_assignment_id)`` لا يتكرر.

    القراءة:
      - الولد (``user``): تسميعاته هو فقط.
      - الخادم / أمين الفصل: تسميعات أولاد فصله.
      - الأدمن العام: كل التسميعات.

    الكتابة:
      - تسجيل التسميع وحفظ المستحقات: خادم أو أمين فصل أو أدمن عام.
      - حذف سجل: أمين فصل أو أدمن عام - اللي غلط في علامة يستخدم التعديل.
    """

    # ------------------------------------------------------------- read
    def query(self) -> Query:
        """Rows this login may see, scoped on the class snapshotted at saving."""
        q = self.db.query(TaskValue)
        if self.user.role == RoleEnum.USER:
            from app.core.data.common import scope_church

            person_id = person_id_for_user(self.db, self.user)
            assignment_ids = assignment_ids_for_person(
                self.db, person_id, role_names=("BOY",)
            )
            return scope_church(q, TaskValue, self.user).filter(
                TaskValue.boy_assignment_id.in_(assignment_ids or [-1])
            )
        return self.classes_query(TaskValue)

    @staticmethod
    def _with_names(query: Query) -> Query:
        """Eager-load everything the response names (boy, task, servant)."""
        return query.options(
            joinedload(TaskValue.boy_assignment).joinedload(UserAssignment.person),
            joinedload(TaskValue.task),
        )

    @staticmethod
    def _annotate_boy_ids(db: Session, rows: list[TaskValue]) -> list[TaskValue]:
        """Attach the legacy ``boy_id`` derived from the boy's assignment."""
        loaded = list(rows)
        person_ids = [
            row.boy_assignment.person_id
            for row in loaded
            if row.boy_assignment is not None
        ]
        mapping = boy_ids_for_persons(db, person_ids)
        for row in loaded:
            person_id = (
                row.boy_assignment.person_id
                if row.boy_assignment is not None
                else None
            )
            row.boy_id = mapping.get(person_id) if person_id is not None else None
        return loaded

    def list(
        self,
        task_id: int | None = None,
        received: bool | None = None,
        class_id: int | None = None,
    ) -> list[TaskValue]:
        """Recitations in scope, newest recitation first.

        ``task_id`` opens one task's own ledger (what the module is about);
        ``received`` splits the dues page from what was already handed over;
        ``class_id`` narrows to one class for the super admin's filter.
        """
        query = self._with_names(self.query())
        if task_id is not None:
            query = query.filter(TaskValue.task_id == task_id)
        if class_id is not None:
            self.ensure_class(class_id)
            query = query.filter(TaskValue.class_id == class_id)
        if received is not None:
            query = query.filter(TaskValue.received == received)
        rows = query.order_by(
            TaskValue.action_date.desc(), TaskValue.id.desc()
        ).all()
        return self._annotate_boy_ids(self.db, rows)

    def get(self, value_id: int) -> TaskValue:
        record = (
            self._with_names(self.query()).filter(TaskValue.id == value_id).first()
        )
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="التسميع غير موجود.",
            )
        return self._annotate_boy_ids(self.db, [record])[0]

    # ------------------------------------------------------------ write
    def create(self, data: TaskValueCreate) -> TaskValue:
        self.ensure_staff()

        task = self.db.get(Task, data.task_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="المسابقة غير موجودة.",
            )
        self.ensure_class(task.class_id)

        boy_assignment_id = data.boy_assignment_id
        if boy_assignment_id is None:
            if data.boy_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="أرسل boy_assignment_id أو boy_id.",
                )
            boy_assignment_ids = assignment_ids_for_boys(self.db, [data.boy_id])
            if not boy_assignment_ids:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="لا يوجد assignment لهذا الولد.",
                )
            boy_assignment_id = boy_assignment_ids[0]

        boy_assignment = get_or_404(
            self.db, UserAssignment, boy_assignment_id, "Boy assignment"
        )
        role = self.db.get(Role, boy_assignment.role_id)
        if role is None or role.name != "BOY":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="That assignment is not a boy assignment.",
            )
        if boy_assignment.class_id is None or boy_assignment.class_id != task.class_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="الولد ليس في فصل هذه المسابقة.",
            )
        ensure_my_class(self.db, self.user, boy_assignment.class_id)
        ensure_my_church(self.db, self.user, boy_assignment.church_id)

        duplicate = (
            self.db.query(TaskValue)
            .filter(
                TaskValue.task_id == task.id,
                TaskValue.boy_assignment_id == boy_assignment.id,
            )
            .first()
        )
        if duplicate is not None:
            boy_name = (
                boy_assignment.person.full_name if boy_assignment.person else "الولد"
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"{boy_name} سمّع «{task.task_name}» من قبل "
                    f"في {duplicate.action_date:%d/%m/%Y}. "
                    "كل مسابقة لها تسجيلها لوحدها."
                ),
            )

        record = TaskValue(
            church_id=self.church_for(class_id=boy_assignment.class_id),
            class_id=boy_assignment.class_id,  # snapshot taken now
            task_id=task.id,
            boy_assignment_id=boy_assignment.id,
            action_date=data.action_date or date.today(),
            received=bool(data.received),
            created_by=self.user_id,
        )
        self.db.add(record)
        self.db.flush()
        # لما الولد يسمّع، قيمة المسابقة تنتقل تلقائيًا لمحفظته.
        if task.value and task.value > 0:
            from app.features.promotion.services import ensure_current_service_year
            from app.features.wallet.services import _consume_budget, wallet_credit

            year = ensure_current_service_year(self.db, record.church_id)
            # The reward comes out of the class yearly token balance too.
            budget_id = _consume_budget(
                self.db,
                user=self.user,
                church_id=record.church_id,
                class_id=record.class_id,
                service_year_id=year.id,
                amount=task.value,
            )
            wallet_credit(
                self.db,
                church_id=record.church_id,
                person_id=boy_assignment.person_id,
                amount=task.value,
                kind="task_reward",
                class_id=record.class_id,
                service_year_id=year.id,
                budget_id=budget_id,
                ref_type="task_value",
                ref_id=record.id,
                note=f"مكافأة مسابقة: {task.task_name}",
                created_by=self.user_id,
            )
        commit(
            self.db,
            f"TaskValue create task={task.id} boy_assignment={boy_assignment.id}",
        )
        return self.get(record.id)

    def update(self, value_id: int, data: TaskValueUpdate) -> TaskValue:
        record = self.get(value_id)  # scoped to the login's class already
        self.ensure_staff()
        apply_update(record, data)
        commit(self.db, f"TaskValue update id={value_id}")
        return record

    def save_dues(self, data: TaskValueDuesBulk) -> list[TaskValue]:
        """The dues page saved at once - every tick lands or none does."""
        self.ensure_staff()
        records = []
        for item in data.items:
            record = self.get(item.id)  # 404 on a row outside this login's class
            record.received = item.received
            records.append(record)
        commit(self.db, f"TaskValue dues saved count={len(records)}")
        return [self.get(record.id) for record in records]

    def delete(self, value_id: int) -> None:
        """Dropping a whole row is an amin action - a servant who ticked a
        recitation wrong uses ``update`` instead."""
        record = self.get(value_id)
        self.ensure_manager()
        self.db.delete(record)
        commit(self.db, f"TaskValue delete id={value_id}")

    def ensure_staff(self) -> None:
        """403 for a boy's login: his recitations are recorded for him."""
        if self.user.role == RoleEnum.USER:
            deny("لا يمكنك تسجيل التسميعات. الخادم أو أمين الفصل يسجّلها.")
