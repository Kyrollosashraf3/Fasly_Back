"""Assignments: which role a person holds, optionally inside one class."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    apply_update,
    commit,
    deny,
    ensure_assignment_scope,
    ensure_assignment_writer,
    ensure_my_church,
    ensure_my_class,
    ensure_staff,
    get_or_404,
    is_manager,
    scope_assignments,
)
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.user_assignment.schemas.user_assignment import (
    UserAssignmentCreate,
    UserAssignmentUpdate,
)


class UserAssignmentService(BaseService):
    """Read within the login's classes; write for amin level and above."""

    def query(self) -> Query:
        return scope_assignments(self.db, self.db.query(UserAssignment), self.user)

    def get_all(self) -> list[UserAssignment]:
        return self.query().order_by(UserAssignment.id).all()

    def get_by_id(self, assignment_id: int) -> UserAssignment:
        assignment = self.query().filter(UserAssignment.id == assignment_id).first()
        if assignment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User assignment {assignment_id} not found.",
            )
        return assignment

    def create(self, data: UserAssignmentCreate) -> UserAssignment:
        self._ensure_create_allowed(data)
        person, role, _ = self._resolve(
            data.person_id,
            data.role_id,
            data.class_id,
            requested_church_id=data.church_id,
            # خادم بيسجّل ولد: يقدر يختار أي فصل في كنيسته (مش فصله بس).
            any_class_in_church=not is_manager(self.user),
        )
        assignment = UserAssignment(
            church_id=self.church_for(
                data.church_id, class_id=data.class_id, person=person
            ),
            person_id=person.id,
            role_id=role.id,
            class_id=data.class_id,
            is_active=True if data.is_active is None else data.is_active,
        )
        self.db.add(assignment)
        commit(self.db, f"Assignment create person={person.id} role={role.id}")
        return assignment

    def update(
        self, assignment_id: int, data: UserAssignmentUpdate
    ) -> UserAssignment:
        assignment = self.get_by_id(assignment_id)
        fields = data.model_dump(exclude_unset=True)
        class_id = fields.get("class_id", assignment.class_id)

        if is_manager(self.user):
            ensure_assignment_scope(self.user, class_id)
        else:
            # A servant may edit a boy's assignment (class / active flag) but may
            # not hand out roles or touch non-boy assignments.
            ensure_staff(self.user)
            current_role = self.db.get(Role, assignment.role_id)
            if current_role is None or current_role.name != "BOY":
                deny("Only a manager can edit this assignment.")
            target_role_id = fields.get("role_id", assignment.role_id)
            target_role = self.db.get(Role, target_role_id)
            if target_role is None or target_role.name != "BOY":
                deny("Only a manager can change this role.")
            if fields.get("person_id", assignment.person_id) != assignment.person_id:
                deny("Only a manager can move an assignment to another person.")
            ensure_my_church(self.db, self.user, assignment.church_id)
            if class_id is not None:
                klass = self.db.get(SchoolClass, class_id)
                ensure_my_church(self.db, self.user, klass.church_id if klass else None)

        person, role, klass = self._resolve(
            fields.get("person_id", assignment.person_id),
            fields.get("role_id", assignment.role_id),
            class_id,
            requested_church_id=None,
            any_class_in_church=not is_manager(self.user),
        )
        if person.church_id != assignment.church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The assignment and the person must belong to the same church.",
            )
        if klass is not None and klass.church_id != assignment.church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The assignment and the class must belong to the same church.",
            )
        apply_update(assignment, data, skip=("church_id",))
        commit(self.db, f"Assignment update id={assignment_id}")
        return assignment

    def delete(self, assignment_id: int) -> None:
        assignment = self.get_by_id(assignment_id)
        ensure_assignment_writer(self.user)
        ensure_assignment_scope(self.user, assignment.class_id)
        self.db.delete(assignment)
        commit(self.db, f"Assignment delete id={assignment_id}")

    def _ensure_create_allowed(self, data: UserAssignmentCreate) -> None:
        """Amin level assigns any role in scope; a servant enrols a boy in any
        class of his own church.

        A servant adds people from the attendance sheet and the people screen:
        he creates the person and the BOY assignment in one go. He still cannot
        hand out any other role, but the class is free: a boy may join a class
        whose servant is someone else (his own class is only the default).
        """
        if is_manager(self.user):
            ensure_assignment_scope(self.user, data.class_id)
            return
        ensure_staff(self.user)
        role = self.db.get(Role, data.role_id)
        if role is None or role.name != "BOY" or data.class_id is None:
            deny("إدارة التعيينات لأمين الفصل فأعلى.")
        klass = self.db.get(SchoolClass, data.class_id)
        ensure_my_church(self.db, self.user, klass.church_id if klass is not None else None)

    def _resolve(
        self,
        person_id: int,
        role_id: int,
        class_id: int | None,
        *,
        requested_church_id: int | None,
        any_class_in_church: bool = False,
    ) -> tuple[Person, Role, SchoolClass | None]:
        person = get_or_404(self.db, Person, person_id, "Person")
        ensure_my_church(self.db, self.user, person.church_id)
        role = get_or_404(self.db, Role, role_id, "Role")
        klass = None
        if class_id is not None:
            klass = get_or_404(self.db, SchoolClass, class_id, "Class")
            ensure_my_church(self.db, self.user, klass.church_id)
            if not any_class_in_church:
                self.ensure_class(class_id)
            if person.church_id != klass.church_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="The person and the class must belong to the same church.",
                )
        if (
            requested_church_id is not None
            and int(requested_church_id) != person.church_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The assignment church must match the person church.",
            )
        return person, role, klass
