"""Shared authorization, tenant isolation, assignment resolution, and query helpers.

Every permission question lives here:
- ``super_admin`` has no church and sees every tenant (optionally narrowed by
  the ``selected_church_id`` header filter).
- ``abona`` (or active ``ABONA`` assignment) sees every class in his own church.
- ``general_admin`` / ``admin`` / ``teacher`` / ``assest`` / ``user`` resolve
  their permissions from their ``person_id`` and active ``user_assigns`` rows
  inside their ``church_id``.

The legacy ``boys`` / ``teachers`` tables no longer exist: every identity is a
``persons`` row, and every business relationship points at a ``user_assigns``
row (``boy_assignment_id`` for participants, ``teacher_assignment_id`` for the
responsible servant/recorder, ``user_assignment_id`` when a record belongs to
exactly one assignment).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable, Iterable

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session, joinedload

from app.config.logger import get_logger
from app.features.attendance.models.attend import Attend
from app.features.church.models.church import Church
from app.features.follow_up.models.follow_up import FollowUp
from app.features.group.models.group import Group
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.subscription.models.subscription import Subscription
from app.features.task_value.models.task_value import TaskValue
from app.features.teacher_check.models.teacher_check import TeacherCheck
from app.features.team.models.team import Team
from app.features.team.models.team_assignment import TeamAssignment
from app.features.trip_attendance.models.trip_attendance import TripAttendance
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum

logger = get_logger(__name__)

MANAGERS = (
    RoleEnum.ADMIN,
    RoleEnum.GENERAL_ADMIN,
    RoleEnum.ABONA,
    RoleEnum.SUPER_ADMIN,
)

STAFF = (
    RoleEnum.TEACHER,
    RoleEnum.ADMIN,
    RoleEnum.GENERAL_ADMIN,
    RoleEnum.ABONA,
    RoleEnum.SUPER_ADMIN,
)

REVIEWERS = STAFF

CLASS_KEEPERS = (RoleEnum.ADMIN, RoleEnum.ABONA, RoleEnum.SUPER_ADMIN)

PERSON_WRITERS = STAFF

ASSIGNMENT_WRITERS = MANAGERS
ROLE_WRITERS = ASSIGNMENT_WRITERS

_ROLE_ENUM_TO_ASSIGNMENT_NAME: dict[RoleEnum, str] = {
    RoleEnum.USER: "BOY",
    RoleEnum.TEACHER: "TEACHER",
    RoleEnum.ADMIN: "ADMIN",
    RoleEnum.GENERAL_ADMIN: "GENERAL_ADMIN",
    RoleEnum.ABONA: "ABONA",
}

_ASSIGNMENT_NAME_TO_ROLE_ENUM: dict[str, RoleEnum] = {
    "BOY": RoleEnum.USER,
    "TEACHER": RoleEnum.TEACHER,
    "ADMIN": RoleEnum.ADMIN,
    "GENERAL_ADMIN": RoleEnum.GENERAL_ADMIN,
    "ABONA": RoleEnum.ABONA,
}

STAFF_ASSIGNMENT_ROLES = ("TEACHER", "ADMIN", "GENERAL_ADMIN", "ABONA", "ASSEST")
SERVANT_ASSIGNMENT_ROLES = ("TEACHER", "ADMIN")
VISITOR_ASSIGNMENT_ROLES = ("TEACHER", "ADMIN", "GENERAL_ADMIN", "ABONA")
PARTICIPANT_ASSIGNMENT_ROLES = ("BOY",)
TARGET_ASSIGNMENT_ROLES = ("BOY", "TEACHER", "ADMIN", "GENERAL_ADMIN", "ABONA")


# ============================================================== who am I


def user_role_names(user: User) -> set[str]:
    """Effective assignment role names held by ``user`` (plus SUPER_ADMIN).

    Active ``user_assigns`` rows are the source of truth.  The primary
    ``users.role`` column is only a fallback for accounts that predate the
    person migration (``person_id`` still empty), so deactivating every
    assignment grants nothing instead of silently keeping the old role.
    """
    if user.role == RoleEnum.SUPER_ADMIN:
        return {"SUPER_ADMIN"}
    names: set[str] = {
        assignment.role.name
        for assignment in getattr(user, "active_assignments", [])
        if assignment.role is not None
    }
    if names:
        return names
    if user.person_id is None:
        mapped = _ROLE_ENUM_TO_ASSIGNMENT_NAME.get(user.role)
        if mapped is not None:
            names.add(mapped)
    return names


def effective_role_enums(user: User) -> set[RoleEnum]:
    """Effective ``RoleEnum`` set: active assignments first, legacy fallback.

    Once a login has a ``person_id`` its roles come exclusively from active
    assignments - an inactive assignment never keeps a role alive.
    """
    if user.role == RoleEnum.SUPER_ADMIN:
        return {RoleEnum.SUPER_ADMIN}
    roles = {
        _ASSIGNMENT_NAME_TO_ROLE_ENUM[name]
        for name in user_role_names(user)
        if name in _ASSIGNMENT_NAME_TO_ROLE_ENUM
    }
    if roles:
        return roles
    # A migrated login with no active assignment has no role at all.
    if user.person_id is not None:
        return set()
    # No assignment data at all: a legacy account before the person backfill.
    return {user.role}


def is_manager(user: User) -> bool:
    return bool(effective_role_enums(user) & set(MANAGERS))


def has_role(user: User, *roles: RoleEnum) -> bool:
    """True when the login holds any of ``roles`` through an active assignment."""
    return bool(effective_role_enums(user) & set(roles))


def is_unrestricted(user: User) -> bool:
    return user.role == RoleEnum.SUPER_ADMIN


def is_only_boy(user: User) -> bool:
    """True when the login holds only the BOY/USER role (no staff assignments)."""
    if user.role == RoleEnum.SUPER_ADMIN:
        return False
    roles = effective_role_enums(user)
    if roles & set(STAFF):
        return False
    if user.person_id is not None:
        # A migrated login with no active assignment is not a boy either: it
        # simply has no access until an assignment is granted again.
        return RoleEnum.USER in roles
    return True


def user_active_assignments(
    db: Session,
    user: User,
    *,
    role_names: Iterable[str] | None = None,
    class_id: int | None = None,
    church_id: int | None = None,
) -> list[UserAssignment]:
    """Active ``UserAssignment`` rows belonging to ``user.person_id``."""
    if user.person_id is None:
        return []
    query = (
        db.query(UserAssignment)
        .options(joinedload(UserAssignment.role), joinedload(UserAssignment.person))
        .join(Role, UserAssignment.role_id == Role.id)
        .filter(
            UserAssignment.person_id == user.person_id,
            UserAssignment.is_active.is_(True),
        )
    )
    scoped_church = church_id if church_id is not None else user.church_id
    if scoped_church is not None:
        query = query.filter(UserAssignment.church_id == scoped_church)
    if role_names is not None:
        query = query.filter(Role.name.in_(list(role_names)))
    if class_id is not None:
        query = query.filter(UserAssignment.class_id == class_id)
    return query.order_by(UserAssignment.id).all()


# ============================================================ tenancy


def my_church_ids(user: User) -> list[int] | None:
    """Churches this login may touch; ``None`` means every church."""
    if user.role == RoleEnum.SUPER_ADMIN:
        selected = getattr(user, "selected_church_id", None)
        return None if selected is None else [int(selected)]
    if user.church_id is None:
        return []
    return [user.church_id]


def default_church_id(db: Session) -> int:
    from app.config.settings import settings

    church = db.query(Church).filter(Church.name == settings.DEFAULT_CHURCH_NAME).first()
    if church is not None:
        return church.id
    church = Church(
        name=settings.DEFAULT_CHURCH_NAME,
        region=settings.DEFAULT_CHURCH_REGION,
        address=settings.DEFAULT_CHURCH_ADDRESS,
        phone=settings.DEFAULT_CHURCH_PHONE,
        phone_2=settings.DEFAULT_CHURCH_PHONE_2,
    )
    db.add(church)
    db.flush()
    return church.id


def target_church_id(
    db: Session,
    user: User,
    requested_church_id: int | None = None,
    *,
    class_id: int | None = None,
    person: Person | None = None,
) -> int:
    """Resolve the tenant a newly written row belongs to, rejecting cross-church writes."""
    if requested_church_id is not None and db.get(Church, int(requested_church_id)) is None:
        deny("That church does not exist.")
    if user.role == RoleEnum.SUPER_ADMIN:
        if requested_church_id is not None:
            selected = getattr(user, "selected_church_id", None)
            if selected is not None and int(selected) != int(requested_church_id):
                deny("You do not have access to that church.")
            if class_id is not None:
                klass = db.get(SchoolClass, class_id)
                if klass is not None and klass.church_id != int(requested_church_id):
                    deny("The selected class belongs to a different church.")
            if person is not None and person.church_id != int(requested_church_id):
                deny("The selected person belongs to a different church.")
            return int(requested_church_id)
        if class_id is not None:
            klass = db.get(SchoolClass, class_id)
            if klass is not None:
                return klass.church_id
        if person is not None and getattr(person, "church_id", None) is not None:
            return person.church_id
        selected = getattr(user, "selected_church_id", None)
        if selected is not None:
            return int(selected)
        return default_church_id(db)

    if user.church_id is None:
        deny("Your account is not assigned to a church.")
    if requested_church_id is not None and int(requested_church_id) != user.church_id:
        deny("You can only write to your own church.")
    if class_id is not None:
        klass = db.get(SchoolClass, class_id)
        if klass is not None and klass.church_id != user.church_id:
            deny("You do not have access to that class.")
    if person is not None and person.church_id != user.church_id:
        deny("You do not have access to that person.")
    return user.church_id


def ensure_my_church(db: Session, user: User, church_id: int | None) -> None:
    ids = my_church_ids(user)
    if ids is None:
        return
    if church_id is None or church_id not in ids:
        deny("You do not have access to that church.")


def scope_church(query: Query, model, user: User) -> Query:
    ids = my_church_ids(user)
    return query if ids is None else query.filter(model.church_id.in_(ids))


def owner_class_id(db: Session, user: User) -> int | None:
    """Single active class for a user when unambiguous, else ``None``."""
    assignments = [
        a
        for a in user_active_assignments(db, user)
        if a.class_id is not None
    ]
    class_ids = sorted({a.class_id for a in assignments})
    if len(class_ids) == 1:
        return class_ids[0]
    return None


def my_class_ids(db: Session, user: User) -> list[int] | None:
    """Every class this login may access via active assignments (``None`` = all)."""
    if user.role == RoleEnum.SUPER_ADMIN:
        selected = getattr(user, "selected_church_id", None)
        if selected is None:
            return None
        return [
            row[0]
            for row in db.query(SchoolClass.id).filter(
                SchoolClass.church_id == int(selected)
            )
        ]

    if user.church_id is None:
        return []

    roles = effective_role_enums(user)
    if RoleEnum.ABONA in roles:
        return [
            row[0]
            for row in db.query(SchoolClass.id).filter(
                SchoolClass.church_id == user.church_id
            )
        ]

    assignments = user_active_assignments(db, user, church_id=user.church_id)
    return sorted({a.class_id for a in assignments if a.class_id is not None})


# ================================================================= guards


def deny(detail: str, code: int = status.HTTP_403_FORBIDDEN) -> None:
    raise HTTPException(status_code=code, detail=detail)


def ensure_roles(user: User, *roles: RoleEnum) -> None:
    if not (effective_role_enums(user) & set(roles)):
        deny("You do not have permission to perform this operation.")


def ensure_manager(user: User) -> None:
    if not is_manager(user):
        deny("Only an amin can do that.")


def ensure_staff(user: User) -> None:
    if is_unrestricted(user):
        return
    if not (effective_role_enums(user) & set(STAFF)):
        deny("You do not have permission to view the directory.")


def ensure_my_class(db: Session, user: User, class_id: int | None) -> None:
    if class_id is None:
        deny("You do not have access to that class.")
    klass = db.get(SchoolClass, class_id)
    ensure_my_church(db, user, klass.church_id if klass is not None else None)
    mine = my_class_ids(db, user)
    if mine is None:
        return
    if class_id not in mine:
        deny("You do not have access to that class.")


def ensure_person_access(db: Session, user: User, person: Person) -> None:
    """403 unless ``user`` may read ``person``."""
    ensure_my_church(db, user, person.church_id)
    if user.role == RoleEnum.SUPER_ADMIN:
        return
    if is_only_boy(user):
        if person.id != user.person_id:
            deny("You can only view your own record.")
        return
    if RoleEnum.ABONA in effective_role_enums(user):
        return
    mine = my_class_ids(db, user) or []
    has_shared_class = (
        db.query(UserAssignment.id)
        .filter(
            UserAssignment.person_id == person.id,
            UserAssignment.church_id == person.church_id,
            UserAssignment.class_id.in_(mine),
        )
        .first()
        is not None
    )
    if not has_shared_class and person.id != user.person_id:
        deny("You do not have access to that person.")


# ================================================== assignment resolution


def resolve_assignment(
    db: Session,
    assignment_id: int,
    *,
    church_id: int | None = None,
    allowed_roles: Iterable[str] | None = None,
    require_active: bool = True,
    require_class: bool = False,
    label: str = "Assignment",
) -> UserAssignment:
    """Load and validate an explicit ``UserAssignment`` by id."""
    assignment = (
        db.query(UserAssignment)
        .options(joinedload(UserAssignment.role), joinedload(UserAssignment.person))
        .filter(UserAssignment.id == assignment_id)
        .first()
    )
    if assignment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{label} {assignment_id} not found.",
        )
    if church_id is not None and assignment.church_id != church_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{label} belongs to a different church.",
        )
    if require_active and not assignment.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{label} is inactive.",
        )
    if require_class and assignment.class_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{label} must belong to a class.",
        )
    if allowed_roles is not None:
        role_name = assignment.role.name if assignment.role is not None else None
        allowed = tuple(allowed_roles)
        if role_name not in allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{label} must have role {' / '.join(allowed)}.",
            )
    return assignment


def resolve_person_assignment(
    db: Session,
    person_id: int,
    *,
    church_id: int,
    class_id: int | None = None,
    allowed_roles: tuple[str, ...],
    require_active: bool = True,
    label: str = "Assignment",
) -> UserAssignment:
    """Resolve one deterministic assignment for ``person_id`` from explicit context.

    Never falls back to ``MIN(id)`` or ``LIMIT 1`` across classes: if more than
    one active assignment matches in the same context, raises 400 asking the
    caller to specify the exact assignment id.
    """
    query = (
        db.query(UserAssignment)
        .options(joinedload(UserAssignment.role), joinedload(UserAssignment.person))
        .join(Role, UserAssignment.role_id == Role.id)
        .filter(
            UserAssignment.person_id == person_id,
            UserAssignment.church_id == church_id,
            Role.name.in_(allowed_roles),
        )
    )
    if require_active:
        query = query.filter(UserAssignment.is_active.is_(True))
    if class_id is not None:
        query = query.filter(UserAssignment.class_id == class_id)
    matches = query.order_by(UserAssignment.id).all()
    if not matches:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No matching {label.lower()} found for this person in that context.",
        )
    if len(matches) == 1:
        return matches[0]
    # Multiple roles inside the exact same (person, church, class) context
    # (e.g. a person who is both ADMIN and TEACHER in the same class): pick by
    # role priority order if distinct roles, otherwise require explicit id.
    for role_name in allowed_roles:
        role_matches = [m for m in matches if m.role and m.role.name == role_name]
        if len(role_matches) == 1:
            return role_matches[0]
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Multiple matching {label.lower()}s exist; pass the explicit assignment id.",
    )


def resolve_actor_assignment(
    db: Session,
    user: User,
    *,
    church_id: int,
    class_id: int | None = None,
    allowed_roles: tuple[str, ...] = VISITOR_ASSIGNMENT_ROLES,
    requested_assignment_id: int | None = None,
    required: bool = True,
) -> UserAssignment | None:
    """Resolve the logged-in actor's contextual assignment (never fake rows)."""
    if requested_assignment_id is not None:
        assignment = resolve_assignment(
            db,
            requested_assignment_id,
            church_id=church_id,
            allowed_roles=allowed_roles,
            require_active=True,
            label="Actor assignment",
        )
        if not is_manager(user) and assignment.person_id != user.person_id:
            deny("You can only use your own assignment.")
        if class_id is not None and assignment.class_id not in (class_id, None):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Actor assignment does not match the target class.",
            )
        return assignment

    if user.person_id is None:
        if required:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Your account is not linked to a person assignment in this church.",
            )
        return None

    candidates = user_active_assignments(
        db, user, role_names=allowed_roles, church_id=church_id
    )
    if not candidates:
        if required:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You have no active assignment in this church.",
            )
        return None

    if class_id is not None:
        class_exact = [c for c in candidates if c.class_id == class_id]
        if class_exact:
            candidates = class_exact
        else:
            church_wide = [
                c
                for c in candidates
                if c.class_id is None
                and c.role is not None
                and c.role.name in ("ABONA", "GENERAL_ADMIN")
            ]
            candidates = church_wide

    if not candidates:
        if required:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You have no active assignment matching that class.",
            )
        return None

    if len(candidates) == 1:
        return candidates[0]

    for role_name in allowed_roles:
        by_role = [c for c in candidates if c.role is not None and c.role.name == role_name]
        if len(by_role) == 1:
            return by_role[0]

    if required:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Multiple active assignments match; specify teacher_assignment_id explicitly.",
        )
    return None


def assignment_ids_for_person(
    db: Session,
    person_id: int | None,
    *,
    church_id: int | None = None,
    class_id: int | None = None,
    role_names: Iterable[str] | None = None,
    active_only: bool = False,
) -> list[int]:
    if person_id is None:
        return []
    query = db.query(UserAssignment.id).filter(
        UserAssignment.person_id == int(person_id)
    )
    if church_id is not None:
        query = query.filter(UserAssignment.church_id == church_id)
    if role_names is not None:
        query = query.join(Role, UserAssignment.role_id == Role.id).filter(
            Role.name.in_(list(role_names))
        )
    if class_id is not None:
        query = query.filter(UserAssignment.class_id == class_id)
    if active_only:
        query = query.filter(UserAssignment.is_active.is_(True))
    return [int(row[0]) for row in query.all()]


def person_ids_for_assignments(
    db: Session, assignment_ids: Iterable[int]
) -> list[int]:
    """Distinct person ids behind a set of assignments, preserving order."""
    ids = {int(a) for a in assignment_ids if a is not None}
    if not ids:
        return []
    rows = (
        db.query(UserAssignment.person_id)
        .filter(UserAssignment.id.in_(ids))
        .distinct()
        .all()
    )
    return [int(row[0]) for row in rows]


def assignment_rows(
    db: Session, assignment_ids: Iterable[int]
) -> dict[int, UserAssignment]:
    """Load assignments (with role + person) by id, keyed by id."""
    ids = {int(a) for a in assignment_ids if a is not None}
    if not ids:
        return {}
    return {
        row.id: row
        for row in db.query(UserAssignment)
        .options(joinedload(UserAssignment.role), joinedload(UserAssignment.person))
        .filter(UserAssignment.id.in_(ids))
        .all()
    }


def assignment_ids_for_people(
    db: Session,
    person_ids: Iterable[int],
    *,
    role_names: Iterable[str] | None = None,
    class_id: int | None = None,
    church_id: int | None = None,
    active_only: bool = True,
) -> list[int]:
    """Assignment ids belonging to any of ``person_ids``, narrowed by role/class."""
    ids = {int(p) for p in person_ids if p is not None}
    if not ids:
        return []
    query = db.query(UserAssignment.id).filter(UserAssignment.person_id.in_(ids))
    if role_names is not None:
        query = query.join(Role, UserAssignment.role_id == Role.id).filter(
            Role.name.in_(list(role_names))
        )
    if class_id is not None:
        query = query.filter(UserAssignment.class_id == class_id)
    if church_id is not None:
        query = query.filter(UserAssignment.church_id == church_id)
    if active_only:
        query = query.filter(UserAssignment.is_active.is_(True))
    return [int(row[0]) for row in query.order_by(UserAssignment.id).all()]


def assignment_ids_for_participants(
    db: Session,
    person_ids: Iterable[int],
    class_id: int | None = None,
    *,
    church_id: int | None = None,
) -> list[int]:
    """The BOY assignments behind a set of person ids (optionally one class)."""
    return assignment_ids_for_people(
        db,
        person_ids,
        role_names=PARTICIPANT_ASSIGNMENT_ROLES,
        class_id=class_id,
        church_id=church_id,
    )


def assignment_ids_for_servants(
    db: Session,
    person_ids: Iterable[int],
    class_id: int | None = None,
    *,
    church_id: int | None = None,
) -> list[int]:
    """The TEACHER/ADMIN assignments behind a set of person ids."""
    return assignment_ids_for_people(
        db,
        person_ids,
        role_names=SERVANT_ASSIGNMENT_ROLES,
        class_id=class_id,
        church_id=church_id,
    )


def assignment_person_map(
    db: Session, assignment_ids: Iterable[int]
) -> dict[int, int]:
    """``assignment_id -> person_id`` for the requested ids."""
    rows = assignment_rows(db, assignment_ids)
    return {assignment_id: row.person_id for assignment_id, row in rows.items()}


def person_assignment_map(
    db: Session,
    person_ids: Iterable[int],
    *,
    role_names: Iterable[str] | None = None,
    class_id: int | None = None,
    church_id: int | None = None,
) -> dict[int, int]:
    """``person_id -> assignment_id`` for the requested people.

    When a person holds more than one matching assignment the lowest id wins;
    callers that need a specific class must pass ``class_id``.
    """
    ids = {int(p) for p in person_ids if p is not None}
    if not ids:
        return {}
    query = db.query(UserAssignment).options(joinedload(UserAssignment.role)).filter(
        UserAssignment.person_id.in_(ids),
        UserAssignment.is_active.is_(True),
    )
    if role_names is not None:
        query = query.join(Role, UserAssignment.role_id == Role.id).filter(
            Role.name.in_(list(role_names))
        )
    if class_id is not None:
        query = query.filter(UserAssignment.class_id == class_id)
    if church_id is not None:
        query = query.filter(UserAssignment.church_id == church_id)
    out: dict[int, int] = {}
    for row in query.order_by(UserAssignment.id).all():
        out.setdefault(row.person_id, row.id)
    return out


def _scope_person_role(
    db: Session,
    query: Query,
    user: User,
    *,
    role_names: Iterable[str],
    class_id: int | None = None,
) -> Query:
    query = scope_church(query, Person, user)
    if is_only_boy(user):
        if user.person_id is None:
            return query.filter(Person.id < 0)
        return query.filter(Person.id == user.person_id)
    ensure_staff(user)
    if class_id is not None:
        ensure_my_class(db, user, class_id)
    mine = my_class_ids(db, user)
    sub = db.query(UserAssignment.person_id).filter(
        UserAssignment.is_active.is_(True)
    )
    church_ids = my_church_ids(user)
    if church_ids is not None:
        sub = sub.filter(UserAssignment.church_id.in_(church_ids))
    sub = sub.join(Role, UserAssignment.role_id == Role.id).filter(
        Role.name.in_(list(role_names))
    )
    if class_id is not None:
        sub = sub.filter(UserAssignment.class_id == class_id)
    elif (
        mine is not None
        and RoleEnum.ABONA not in effective_role_enums(user)
        and user.role != RoleEnum.SUPER_ADMIN
    ):
        sub = sub.filter(UserAssignment.class_id.in_(mine or [-1]))
    return query.filter(Person.id.in_(sub))


def scope_participant_persons(
    db: Session,
    query: Query,
    user: User,
    *,
    class_id: int | None = None,
) -> Query:
    """Person rows that hold a BOY assignment this login may see."""
    return _scope_person_role(
        db, query, user, role_names=PARTICIPANT_ASSIGNMENT_ROLES, class_id=class_id
    )


def scope_servant_persons(
    db: Session,
    query: Query,
    user: User,
    *,
    class_id: int | None = None,
) -> Query:
    """Person rows that hold a TEACHER/ADMIN assignment this login may see."""
    return _scope_person_role(
        db, query, user, role_names=SERVANT_ASSIGNMENT_ROLES, class_id=class_id
    )


def group_owner_map(db: Session) -> dict[int, int]:
    """``boy_assignment_id -> teacher_assignment_id`` for every group row."""
    return {
        boy_assignment_id: teacher_assignment_id
        for boy_assignment_id, teacher_assignment_id in db.query(
            Group.boy_assignment_id, Group.teacher_assignment_id
        ).all()
    }


def group_boy_assignment_ids_for_teacher(
    db: Session, teacher_assignment_id: int
) -> list[int]:
    """The participant assignments filed under one servant assignment."""
    return [
        int(row[0])
        for row in db.query(Group.boy_assignment_id)
        .filter(Group.teacher_assignment_id == teacher_assignment_id)
        .all()
    ]


def annotate_follow_ups(db: Session, records: Iterable[FollowUp]) -> list[FollowUp]:
    """Warm the assignment/person links a follow-up response reads."""
    rows = list(records)
    for record in rows:
        if record.boy_assignment is not None:
            _ = record.boy_assignment.person
        if record.teacher_assignment is not None:
            _ = record.teacher_assignment.person
    return rows


def ensure_assignment_not_referenced(db: Session, assignment_id: int) -> None:
    """Reject deletion (409) when historical or active feature rows reference this assignment."""
    checks = [
        ("attendance", Attend, Attend.user_assignment_id == assignment_id),
        (
            "follow-up",
            FollowUp,
            or_(
                FollowUp.boy_assignment_id == assignment_id,
                FollowUp.teacher_assignment_id == assignment_id,
            ),
        ),
        (
            "group",
            Group,
            or_(
                Group.boy_assignment_id == assignment_id,
                Group.teacher_assignment_id == assignment_id,
            ),
        ),
        ("task recitation", TaskValue, TaskValue.boy_assignment_id == assignment_id),
        ("teacher check", TeacherCheck, TeacherCheck.teacher_assignment_id == assignment_id),
        (
            "subscription",
            Subscription,
            or_(
                Subscription.boy_assignment_id == assignment_id,
                Subscription.teacher_assignment_id == assignment_id,
            ),
        ),
        (
            "trip attendance",
            TripAttendance,
            or_(
                TripAttendance.boy_assignment_id == assignment_id,
                TripAttendance.teacher_assignment_id == assignment_id,
            ),
        ),
        ("team membership", TeamAssignment, TeamAssignment.assignment_id == assignment_id),
    ]
    for label, model, expr in checks:
        if db.query(model.id).filter(expr).first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Cannot delete assignment {assignment_id}: referenced by {label} records. "
                    "Deactivate it (is_active=false) instead."
                ),
            )


# =========================================================== query scopes


def scope_classes(db: Session, query: Query, model, user: User) -> Query:
    query = scope_church(query, model, user)
    class_ids = my_class_ids(db, user)
    return query if class_ids is None else query.filter(model.class_id.in_(class_ids))


def scope_attendance(db: Session, query: Query, user: User) -> Query:
    query = scope_church(query, Attend, user)
    if is_only_boy(user):
        if user.person_id is None:
            return query.filter(Attend.id < 0)
        return query.join(
            UserAssignment, Attend.user_assignment_id == UserAssignment.id
        ).filter(UserAssignment.person_id == user.person_id)
    class_ids = my_class_ids(db, user)
    return query if class_ids is None else query.filter(Attend.class_id.in_(class_ids))


@dataclass(frozen=True)
class TeamScope:
    team_id: int
    church_id: int
    class_id: int
    assignment_ids: list[int]
    boy_assignment_ids: list[int]
    teacher_assignment_ids: list[int]
    person_ids: list[int]
    boy_person_ids: list[int]
    teacher_person_ids: list[int]

    #: Backwards-compatible aliases used by callers that predate the rename.
    @property
    def boy_ids(self) -> list[int]:
        return self.boy_person_ids

    @property
    def teacher_ids(self) -> list[int]:
        return self.teacher_person_ids


def scoped_team(db: Session, user: User, team_id: int | None) -> TeamScope | None:
    if team_id is None:
        return None
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Team {team_id} not found.",
        )
    ensure_my_church(db, user, team.church_id)
    mine = my_class_ids(db, user)
    if mine is not None and team.class_id not in mine:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Team {team_id} not found.",
        )
    rows = (
        db.query(UserAssignment.id, UserAssignment.person_id, Role.name)
        .join(TeamAssignment, TeamAssignment.assignment_id == UserAssignment.id)
        .join(Role, Role.id == UserAssignment.role_id)
        .filter(
            TeamAssignment.team_id == team.id,
            TeamAssignment.church_id == team.church_id,
        )
        .all()
    )
    assignment_ids = [int(a_id) for a_id, _, _ in rows]
    boy_assignment_ids = [int(a_id) for a_id, _, role in rows if role == "BOY"]
    teacher_assignment_ids = [
        int(a_id) for a_id, _, role in rows if role in ("TEACHER", "ADMIN")
    ]
    person_ids = list(dict.fromkeys(int(p_id) for _, p_id, _ in rows))
    boy_person_ids = list(
        dict.fromkeys(int(p_id) for _, p_id, role in rows if role == "BOY")
    )
    teacher_person_ids = list(
        dict.fromkeys(
            int(p_id) for _, p_id, role in rows if role in ("TEACHER", "ADMIN")
        )
    )
    return TeamScope(
        team_id=team.id,
        church_id=team.church_id,
        class_id=team.class_id,
        assignment_ids=assignment_ids,
        boy_assignment_ids=boy_assignment_ids,
        teacher_assignment_ids=teacher_assignment_ids,
        person_ids=person_ids,
        boy_person_ids=boy_person_ids,
        teacher_person_ids=teacher_person_ids,
    )


def scope_follow_ups(db: Session, query: Query, user: User) -> Query:
    church_ids = my_church_ids(user)
    if user.role == RoleEnum.SUPER_ADMIN and church_ids is None:
        return query
    query = scope_church(query, FollowUp, user)
    if user.role == RoleEnum.SUPER_ADMIN:
        return query
    roles = effective_role_enums(user)
    if is_only_boy(user):
        ids = assignment_ids_for_person(
            db, user.person_id, church_id=user.church_id, role_names=("BOY",)
        )
        return query.filter(FollowUp.boy_assignment_id.in_(ids or [-1]))
    if roles == {RoleEnum.TEACHER} or (
        RoleEnum.TEACHER in roles and not (roles & {RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.ABONA})
    ):
        ids = assignment_ids_for_person(
            db,
            user.person_id,
            church_id=user.church_id,
            role_names=VISITOR_ASSIGNMENT_ROLES,
        )
        return query.filter(FollowUp.teacher_assignment_id.in_(ids or [-1]))
    class_ids = my_class_ids(db, user) or []
    if RoleEnum.ABONA in roles:
        return query.filter(
            or_(FollowUp.class_id.in_(class_ids), FollowUp.class_id.is_(None))
        )
    return query.filter(FollowUp.class_id.in_(class_ids or [-1]))


def scope_checks(db: Session, query: Query, user: User) -> Query:
    ensure_roles(user, *REVIEWERS)
    church_ids = my_church_ids(user)
    if user.role == RoleEnum.SUPER_ADMIN and church_ids is None:
        return query
    query = scope_church(query, TeacherCheck, user)
    if user.role == RoleEnum.SUPER_ADMIN:
        return query
    roles = effective_role_enums(user)
    if not (roles & {RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.ABONA}):
        ids = assignment_ids_for_person(
            db,
            user.person_id,
            church_id=user.church_id,
            role_names=SERVANT_ASSIGNMENT_ROLES,
        )
        return query.filter(TeacherCheck.teacher_assignment_id.in_(ids or [-1]))
    class_ids = my_class_ids(db, user) or []
    return query.filter(TeacherCheck.class_id.in_(class_ids or [-1]))


def scope_users(db: Session, query: Query, user: User) -> Query:
    church_ids = my_church_ids(user)
    if user.role == RoleEnum.SUPER_ADMIN and church_ids is None:
        return query
    query = scope_church(query, User, user)
    if user.role == RoleEnum.SUPER_ADMIN:
        return query
    if not is_manager(user):
        return query.filter(User.id == user.id)
    if RoleEnum.ABONA in effective_role_enums(user):
        return query
    class_ids = my_class_ids(db, user) or []
    person_ids = [
        row[0]
        for row in db.query(UserAssignment.person_id)
        .filter(
            UserAssignment.church_id == user.church_id,
            UserAssignment.class_id.in_(class_ids or [-1]),
        )
        .distinct()
    ]
    return query.filter(
        or_(User.id == user.id, User.person_id.in_(person_ids or [-1]))
    )


def scope_persons(
    db: Session,
    query: Query,
    user: User,
    *,
    class_id: int | None = None,
    role_name: str | None = None,
) -> Query:
    """Shared person rows scoped by church, optional role/class, and caller scope."""
    query = scope_church(query, Person, user)
    if is_only_boy(user):
        if user.person_id is None:
            return query.filter(Person.id < 0)
        return query.filter(Person.id == user.person_id)

    ensure_staff(user)
    mine = my_class_ids(db, user)
    roles = effective_role_enums(user)
    needs_assignment_filter = (
        class_id is not None
        or role_name is not None
        or (mine is not None and RoleEnum.ABONA not in roles and user.role != RoleEnum.SUPER_ADMIN)
    )
    if not needs_assignment_filter:
        return query

    assign_q = db.query(UserAssignment.person_id).filter(
        UserAssignment.is_active.is_(True)
    )
    c_ids = my_church_ids(user)
    if c_ids is not None:
        assign_q = assign_q.filter(UserAssignment.church_id.in_(c_ids))
    if role_name is not None:
        assign_q = assign_q.join(Role, UserAssignment.role_id == Role.id).filter(
            Role.name == role_name
        )
    if class_id is not None:
        ensure_my_class(db, user, class_id)
        assign_q = assign_q.filter(UserAssignment.class_id == class_id)
    elif mine is not None and RoleEnum.ABONA not in roles and user.role != RoleEnum.SUPER_ADMIN:
        assign_q = assign_q.filter(UserAssignment.class_id.in_(mine or [-1]))
    return query.filter(Person.id.in_(assign_q))


def ensure_person_writer(user: User) -> None:
    if is_only_boy(user):
        deny("إضافة بيانات الأشخاص للخادم أو أمين الفصل فأعلى.")


def ensure_person_editor(user: User, person: Person) -> None:
    if is_only_boy(user) and user.person_id == person.id:
        return
    ensure_person_writer(user)


def ensure_person_in_scope(db: Session, user: User, person: Person) -> None:
    ensure_person_access(db, user, person)


def scope_assignments(db: Session, query: Query, user: User) -> Query:
    if is_only_boy(user):
        if user.person_id is None:
            return query.filter(UserAssignment.id < 0)
        return scope_church(query, UserAssignment, user).filter(
            UserAssignment.person_id == user.person_id
        )
    ensure_staff(user)
    if user.role == RoleEnum.SUPER_ADMIN or RoleEnum.ABONA in effective_role_enums(user):
        return scope_church(query, UserAssignment, user)
    return scope_classes(db, query, UserAssignment, user)


def ensure_assignment_writer(user: User) -> None:
    if not is_manager(user):
        deny("إدارة التعيينات لأمين الفصل فأعلى.")


def ensure_assignment_scope(user: User, class_id: int | None) -> None:
    ensure_assignment_writer(user)
    if class_id is None and user.role != RoleEnum.SUPER_ADMIN and RoleEnum.ABONA not in effective_role_enums(user):
        deny("التعيين بدون فصل يحتاج أمين الكنيسة أو مالك المنصة.")


def ensure_role_writer(user: User) -> None:
    if not is_manager(user):
        deny("إدارة الأدوار لأمين الفصل فأعلى.")


# ================================================================ helpers


def get_or_404(
    db: Session, model: Any, record_id: int, label: str = "Record"
) -> Any:
    record = db.get(model, record_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{label} {record_id} not found.",
        )
    return record


def commit(db: Session, context: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.warning("Conflict while %s: %s", context, exc.orig)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That record conflicts with an existing one.",
        ) from exc
    except Exception:
        db.rollback()
        logger.exception("Database error while %s", context)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database error.",
        ) from None


def ensure_unique(
    db: Session,
    model: Any,
    field: str,
    value: str | None,
    exclude_id: int | None = None,
    label: str = "Record",
) -> None:
    if value is None:
        return
    query = db.query(model).filter(getattr(model, field) == value)
    if exclude_id is not None:
        query = query.filter(model.id != exclude_id)
    if query.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{label}: '{value}' already exists.",
        )


def ensure_phone_free(
    db: Session,
    *,
    phone: str | None = None,
    phone2: str | None = None,
    exclude_person_id: int | None = None,
    exclude_user_id: int | None = None,
    label: str = "Record",
) -> None:
    """409 when any provided phone is already used on ``Person`` or ``User``."""
    seen: set[str] = set()
    for raw in (phone, phone2):
        if not raw:
            continue
        p = normalise_phone(raw)
        if not p or p in seen:
            continue
        seen.add(p)

        user_q = db.query(User).filter(User.phone == p)
        if exclude_user_id is not None:
            user_q = user_q.filter(User.id != exclude_user_id)
        if exclude_person_id is not None:
            user_q = user_q.filter(
                or_(User.person_id.is_(None), User.person_id != exclude_person_id)
            )
        if user_q.first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{label}: phone '{p}' already exists.",
            )

        person_q = db.query(Person).filter(
            or_(Person.phone == p, Person.phone_2 == p)
        )
        if exclude_person_id is not None:
            person_q = person_q.filter(Person.id != exclude_person_id)
        if person_q.first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{label}: phone '{p}' already exists.",
            )


def apply_update(
    record,
    data,
    *,
    skip: tuple[str, ...] = (),
    strip: tuple[str, ...] = (),
) -> None:
    for field in data.model_fields_set:
        if field in skip:
            continue
        value = getattr(data, field)
        if field in strip and isinstance(value, str):
            value = value.strip()
        setattr(record, field, value)


def bulk_create(
    create_fn: Callable[[Any], Any],
    items: Iterable[Any],
    *,
    label: str,
    name_attr: str,
) -> dict:
    created: list[Any] = []
    failed: list[dict] = []
    for item in items:
        try:
            created.append(create_fn(item))
        except HTTPException as exc:
            if exc.status_code in (
                status.HTTP_401_UNAUTHORIZED,
                status.HTTP_403_FORBIDDEN,
            ):
                raise
            failed.append({name_attr: getattr(item, name_attr, None), "error": exc.detail})
    logger.info("%s bulk: created=%d failed=%d", label, len(created), len(failed))
    return {"created": created, "failed": failed}


def normalise_name(value: Any) -> str:
    return " ".join(str(value).split()).lower()


def normalise_phone(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    cleaned = re.sub(r"\D", "", value)
    if cleaned.startswith("0020"):
        cleaned = "0" + cleaned[4:]
    elif cleaned.startswith("20") and len(cleaned) >= 12:
        cleaned = "0" + cleaned[2:]
    if len(cleaned) == 10 and cleaned.startswith("1"):
        cleaned = "0" + cleaned
    return cleaned


_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def is_past_friday(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, str):
        match = _DATE_RE.match(value.strip())
        if not match:
            return False
        try:
            value = date(int(match[1]), int(match[2]), int(match[3]))
        except ValueError:
            return False
    return value.weekday() == 4 and value <= date.today()


# ==================================================== assignment sync


def role_by_name(db: Session, name: str) -> Role:
    """The stable ``roles`` row, created on demand (older DBs may lack one)."""
    role = db.query(Role).filter(Role.name == name).first()
    if role is None:
        role = Role(name=name)
        db.add(role)
        db.flush()
    return role


def role_name_for_enum(role: RoleEnum) -> str | None:
    return _ROLE_ENUM_TO_ASSIGNMENT_NAME.get(role)


def available_phone(
    db: Session, phone: str | None, *, person_id: int | None = None
) -> str | None:
    """A phone that ``persons`` can hold without breaking its global unique key."""
    phone = normalise_phone(phone) if phone else None
    if not phone:
        return None
    query = db.query(Person.id).filter(Person.phone == phone)
    if person_id is not None:
        query = query.filter(Person.id != person_id)
    if query.first() is not None:
        return None
    return phone


#: Backwards-compatible alias used by older imports.
_available_phone = available_phone


def ensure_assignment(
    db: Session,
    *,
    person_id: int,
    church_id: int,
    role_name: str,
    class_id: int | None = None,
    is_active: bool = True,
) -> UserAssignment:
    """Find (or create) the unique assignment for one person/role/church/class."""
    role = role_by_name(db, role_name)
    query = db.query(UserAssignment).filter(
        UserAssignment.person_id == person_id,
        UserAssignment.church_id == church_id,
        UserAssignment.role_id == role.id,
    )
    if class_id is None:
        query = query.filter(UserAssignment.class_id.is_(None))
    else:
        query = query.filter(UserAssignment.class_id == class_id)
    assignment = query.first()
    if assignment is None:
        assignment = UserAssignment(
            person_id=person_id,
            church_id=church_id,
            role_id=role.id,
            class_id=class_id,
            is_active=is_active,
        )
        db.add(assignment)
        db.flush()
    elif is_active and not assignment.is_active:
        assignment.is_active = True
    return assignment


def deactivate_role_assignments(
    db: Session,
    *,
    person_id: int,
    church_id: int,
    role_name: str,
    keep_class_ids: Iterable[int | None],
) -> None:
    """Deactivate class assignments a stage amin is no longer answerable for."""
    role = role_by_name(db, role_name)
    keep = {class_id for class_id in keep_class_ids}
    rows = (
        db.query(UserAssignment)
        .filter(
            UserAssignment.person_id == person_id,
            UserAssignment.church_id == church_id,
            UserAssignment.role_id == role.id,
            UserAssignment.is_active.is_(True),
        )
        .all()
    )
    for row in rows:
        if row.class_id not in keep:
            row.is_active = False
