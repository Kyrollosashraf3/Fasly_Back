"""Save the GPS point of a person's house onto ``persons``.

Boys and servants share the same columns (``persons.latitude/longitude``);
only the role / permission differs:

* a servant / amin standing in front of the house saves a point for a BOY
  assignment in his scope;
* a boy logged into his own account saves his own point (``/boys/me``);
* a manager saves a servant's point.

If the caller also sends ``status`` (``FollowEnum``) while saving a boy's
point, a follow-up row is written in the same transaction.
"""

from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status

from app.core.data.base import BaseService
from app.core.data.common import (
    PARTICIPANT_ASSIGNMENT_ROLES,
    STAFF_ASSIGNMENT_ROLES,
    assignment_ids_for_person,
    commit,
    deny,
    ensure_boy_access,
    ensure_manager,
    ensure_person_access,
    is_only_boy,
    resolve_actor_assignment,
    resolve_assignment,
)
from app.features.follow_up.models.follow_up import FollowUp
from app.features.group.models.group import Group
from app.features.location.schemas.location import (
    BoyLocationResponse,
    LocationRecord,
    TeacherLocationRecord,
    TeacherLocationResponse,
)
from app.features.user_assignment.models.user_assignment import UserAssignment


class BoyLocationService(BaseService):
    """write: any staff member for a boy in scope | a boy for himself
    read : same scope as the boys list (a boy only sees his own point)

    ``boy_id`` in every signature/response is a BOY ``user_assigns.id``.
    """

    # -------------------------------------------------------------- helpers
    def _boy_assignment(self, boy_assignment_id: int) -> UserAssignment:
        assignment = resolve_assignment(
            self.db,
            boy_assignment_id,
            allowed_roles=PARTICIPANT_ASSIGNMENT_ROLES,
            require_active=True,
            label="Boy",
        )
        ensure_boy_access(self.db, self.user, assignment)
        return assignment

    def _own_boy_assignment(self) -> UserAssignment:
        if not is_only_boy(self.user) or self.user.person_id is None:
            deny("This route is only for a boy's own account.")
        ids = assignment_ids_for_person(
            self.db,
            self.user.person_id,
            church_id=self.user.church_id,
            role_names=PARTICIPANT_ASSIGNMENT_ROLES,
            active_only=True,
        )
        if not ids:
            deny("Your account has no active boy assignment.")
        return self._boy_assignment(ids[0])

    @staticmethod
    def _response(
        assignment: UserAssignment, follow_up_id: int | None = None
    ) -> BoyLocationResponse:
        person = assignment.person
        return BoyLocationResponse(
            boy_id=assignment.id,
            boy_name=person.full_name,
            latitude=person.latitude,
            longitude=person.longitude,
            updated_at=person.updated_at,
            follow_up_id=follow_up_id,
        )

    def _visitor_assignment_id(self, boy: UserAssignment) -> int:
        """Who is recorded as the visiting servant: the logged-in actor's
        assignment, else the servant of the boy's follow-up group."""
        actor = resolve_actor_assignment(
            self.db,
            self.user,
            church_id=boy.church_id,
            class_id=boy.class_id,
            required=False,
        )
        if actor is not None:
            return actor.id
        group = (
            self.db.query(Group).filter(Group.boy_assignment_id == boy.id).first()
        )
        if group is not None:
            return group.teacher_assignment_id
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "No servant assignment found for this visit, so a follow-up "
                "cannot be logged. Save the location first, then assign a servant."
            ),
        )

    # ---------------------------------------------------------------- writes
    def record(
        self, boy_assignment_id: int | None, data: LocationRecord
    ) -> BoyLocationResponse:
        """``boy_assignment_id=None`` means the caller is the boy himself."""
        if boy_assignment_id is None:
            boy = self._own_boy_assignment()
        else:
            boy = self._boy_assignment(boy_assignment_id)

        person = boy.person
        person.latitude = data.latitude
        person.longitude = data.longitude

        follow_up = None
        if data.status is not None and not is_only_boy(self.user):
            follow_up = FollowUp(
                teacher_assignment_id=self._visitor_assignment_id(boy),
                boy_assignment_id=boy.id,
                church_id=boy.church_id,
                class_id=boy.class_id,  # historical snapshot
                action_date=date.today(),
                status=data.status,
                note=data.note,
                recorded_by=self.user_id,
            )
            self.db.add(follow_up)

        self.db.flush()  # updated_at + follow-up id before commit
        result = self._response(boy, follow_up.id if follow_up is not None else None)
        commit(
            self.db,
            f"Boy location save assignment={boy.id} by user={self.user_id}"
            + (f" follow_up={follow_up.id}" if follow_up is not None else ""),
        )
        return result

    # ----------------------------------------------------------------- reads
    def current(self, boy_assignment_id: int) -> BoyLocationResponse | None:
        boy = self._boy_assignment(boy_assignment_id)
        if boy.person.latitude is None or boy.person.longitude is None:
            return None
        return self._response(boy)


class TeacherLocationService(BaseService):
    """A manager saves a servant's home point. ``teacher_id`` is the servant's
    ``user_assigns.id``."""

    def record(
        self, teacher_assignment_id: int, data: TeacherLocationRecord
    ) -> TeacherLocationResponse:
        ensure_manager(self.user)
        assignment = resolve_assignment(
            self.db,
            teacher_assignment_id,
            allowed_roles=STAFF_ASSIGNMENT_ROLES,
            require_active=True,
            label="Servant",
        )
        person = assignment.person
        ensure_person_access(self.db, self.user, person)
        person.latitude = data.latitude
        person.longitude = data.longitude
        self.db.flush()
        result = TeacherLocationResponse(
            teacher_id=assignment.id,
            teacher_name=person.full_name,
            latitude=person.latitude,
            longitude=person.longitude,
            updated_at=person.updated_at,
        )
        commit(
            self.db,
            f"Servant location save assignment={assignment.id} by user={self.user_id}",
        )
        return result