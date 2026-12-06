"""Boys master data - the main directory the whole app revolves around."""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    apply_update,
    assignment_ids_for_boys,
    assignment_ids_for_teachers,
    bulk_create,
    commit,
    deactivate_role_assignments,
    ensure_name_free,
    ensure_person_for_legacy,
    ensure_teacher_access,
    get_or_404,
    is_only_boy,
    scope_boys,
    scoped_team,
)
from app.features.boy.names import ensure_full_name, ensure_name_addable
from app.features.boy.models.boy import Boy
from app.features.group.models.group import Group
from app.features.teacher.models.teacher import Teacher
from app.features.boy.schemas.boy import BoyCreate, BoyUpdate

#: ``teacher_id`` is not a column - it files the boy under a servant's
#: follow-up group, so it is handled apart from the plain PATCH fields.
_ASSIGN = "teacher_id"

#: The payload said nothing about the group (``null`` means "drop it").
_NOT_SENT = object()


class BoyService(BaseService):
    """read : super_admin all | admin his class | teacher his class | boy himself
    write: super_admin all | admin his class | teacher his class
    """


    def query(self) -> Query:
        return scope_boys(self.db, self.db.query(Boy), Boy, self.user, Boy.id)

    def list(
        self,
        class_id: int | None = None,
        issue_flag: bool | None = None,
        team_id: int | None = None,
    ) -> list[Boy]:
        query = self.query()
        if class_id is not None:
            self.ensure_class(class_id)
            query = query.filter(Boy.class_id == class_id)
        if issue_flag is not None:
            query = query.filter(Boy.issue_flag == issue_flag)
        team = scoped_team(self.db, self.user, team_id)
        if team is not None:
            query = query.filter(Boy.id.in_(team.boy_ids))
        return query.order_by(Boy.boy_name).all()

    def get(self, boy_id: int) -> Boy:
        boy = self.query().filter(Boy.id == boy_id).first()
        if boy is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Boy {boy_id} not found.",
            )
        return boy

    def create(self, data: BoyCreate, *, from_sheet: bool = False) -> Boy:
        """File a new boy.

        A form answer is checked against every name this login can see: three
        parts, and nobody already on file. A sheet row keeps the rule it always
        had - one boy per name per class - because a spreadsheet cannot answer
        a question back mid-import.
        """
        self._ensure_may_write()
        self.ensure_class(data.class_id)
        boy_name = " ".join(data.boy_name.split())

        if from_sheet:
            ensure_name_free(
                self.db, Boy, "boy_name", boy_name, data.class_id, label="Boy"
            )
        else:
            ensure_full_name(boy_name)
            ensure_name_addable(
                self.db,
                self.user,
                boy_name,
                confirm_similar=data.confirm_similar,
            )

        boy = Boy(
            boy_name=boy_name,
            church_id=self.church_for(data.church_id, class_id=data.class_id),
            gender=data.gender,
            birth_date=data.birth_date,
            phone=data.phone,
            phone_2=data.phone_2,
            zone=data.zone,
            address=data.address,
            latitude=data.latitude,
            longitude=data.longitude,
            father_name=data.father_name,
            national_id=data.national_id,
            skills=data.skills,
            class_id=data.class_id,
            last_visit_date=data.last_visit_date,
            note=data.note,
            issue_flag=data.issue_flag,
        )
        self.db.add(boy)
        self.db.flush()  # the person bridge and the group row need boy.id
        self._sync_person(boy)
        if data.teacher_id is not None:
            self._assign_servant(boy, data.teacher_id)
        commit(self.db, f"Boy create name={data.boy_name}")
        return boy

    def add_list(self, items: list[BoyCreate]) -> dict:
        """Bulk import - a bad row never stops the rest. The write permission
        is checked once up front so a login without it gets a single 403
        instead of one failure per row."""
        self._ensure_may_write()
        return bulk_create(
            lambda item: self.create(item, from_sheet=True),
            items,
            label="boys",
            name_attr="boy_name",
        )

    def update(self, boy_id: int, data: BoyUpdate) -> Boy:
        self._ensure_may_write()
        boy = self.get(boy_id)
        self.ensure_class(boy.class_id)

        old_class = boy.class_id
        teacher_id = data.teacher_id if _ASSIGN in data.model_fields_set else _NOT_SENT
        apply_update(boy, data, skip=(_ASSIGN,), strip=("boy_name",))
        self.ensure_class(boy.class_id)
        self.db.flush()
        self._sync_person(boy)

        if teacher_id is _NOT_SENT:
            # Moving class silently ends the membership: a servant of another
            # class cannot keep a boy he is no longer allowed to see.
            if boy.class_id != old_class:
                self._drop_group(boy.id)
        elif teacher_id is None:
            self._drop_group(boy.id)
        else:
            self._assign_servant(boy, teacher_id)

        commit(self.db, f"Boy update id={boy_id}")
        return boy

    def delete(self, boy_id: int) -> None:
        boy = self.get(boy_id)
        self._ensure_may_write()
        self.db.delete(boy)
        # A boy with attendance / follow-up history is refused by RESTRICT.
        commit(self.db, f"Boy delete id={boy_id}")

    # -------------------------------------------------------------- internals
    def _sync_person(self, boy: Boy):
        """Mirror this legacy boy row into ``persons`` + his ``BOY`` assignment.

        The assignment is what every query and permission check uses now; the
        legacy row and the person row stay in step by phone/name.
        """
        person, _ = ensure_person_for_legacy(
            self.db,
            boy,
            name_attr="boy_name",
            role_name="BOY",
            is_boy=True,
            class_id=boy.class_id,
        )
        # Keep the linked login pointing at the unified directory.
        from app.features.user.models.user import User

        self.db.query(User).filter(
            User.boy_id == boy.id, User.person_id.is_(None)
        ).update({User.person_id: person.id}, synchronize_session=False)
        # A boy has one current class: once he moves, the old class assignment
        # becomes history rather than remaining active.
        deactivate_role_assignments(
            self.db,
            person_id=person.id,
            church_id=boy.church_id,
            role_name="BOY",
            keep_class_ids=[boy.class_id],
        )
        return person

    def _ensure_may_write(self) -> None:
        """A boy login may read his own row but never write it."""
        if is_only_boy(self.user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the class amin, the super admin or a servant can do that.",
            )

    def _drop_group(self, boy_id: int) -> None:
        assignment_ids = assignment_ids_for_boys(self.db, [boy_id])
        if not assignment_ids:
            return
        self.db.query(Group).filter(
            Group.boy_assignment_id.in_(assignment_ids)
        ).delete(synchronize_session=False)

    def _assign_servant(self, boy: Boy, teacher_id: int) -> None:
        """File the boy under a servant's follow-up group.

        Same contract as ``POST /groups/assign``: the servant must exist, live
        in the boy's class and be visible to this login - and since a boy
        belongs to exactly one group, any previous row is dropped first.
        """
        teacher = get_or_404(self.db, Teacher, teacher_id, "Servant")
        ensure_teacher_access(self.db, self.user, teacher)
        if teacher.class_id != boy.class_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Servant '{teacher.teacher_name}' is not in "
                    f"'{boy.boy_name}'s class."
                ),
            )
        boy_assignments = assignment_ids_for_boys(self.db, [boy.id], boy.class_id)
        teacher_assignments = assignment_ids_for_teachers(
            self.db, [teacher.id], boy.class_id
        )
        if not boy_assignments or not teacher_assignments:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Boy '{boy.boy_name}' or servant "
                    f"'{teacher.teacher_name}' has no assignment in that class."
                ),
            )
        self._drop_group(boy.id)
        self.db.add(
            Group(
                teacher_assignment_id=teacher_assignments[0],
                boy_assignment_id=boy_assignments[0],
                teacher_id=teacher.id,
                boy_id=boy.id,
                church_id=self.church_for(class_id=boy.class_id, person=boy),
            )
        )
