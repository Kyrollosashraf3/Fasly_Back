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

# ============================================================ constants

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

# ``roles.name`` -> ``RoleEnum``. SUPER_ADMIN is not an assignment role: it is
# read from ``users.role`` only.
_ASSIGNMENT_NAME_TO_ROLE_ENUM: dict[str, RoleEnum] = {
    "BOY": RoleEnum.USER,
    "TEACHER": RoleEnum.TEACHER,
    "ADMIN": RoleEnum.ADMIN,
    "GENERAL_ADMIN": RoleEnum.GENERAL_ADMIN,
    "ABONA": RoleEnum.ABONA,
    "ASSISTANT": RoleEnum.ASSISTANT,
    "inventory_assistant": RoleEnum.INVENTORY_ASSISTANT,
}

STAFF_ASSIGNMENT_ROLES = ("TEACHER", "ADMIN", "GENERAL_ADMIN", "ABONA")
SERVANT_ASSIGNMENT_ROLES = ("TEACHER", "ADMIN")
VISITOR_ASSIGNMENT_ROLES = ("TEACHER", "ADMIN", "GENERAL_ADMIN", "ABONA")
PARTICIPANT_ASSIGNMENT_ROLES = ("BOY",)
TARGET_ASSIGNMENT_ROLES = ("BOY", "TEACHER", "ADMIN", "GENERAL_ADMIN", "ABONA")


# ============================================================== who am I


def is_unrestricted(user: User) -> bool:
    return user.role == RoleEnum.SUPER_ADMIN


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


def effective_role_enums(user: User) -> set[RoleEnum]:
    """Roles held by ``user``: SUPER_ADMIN from ``users.role``, the rest from
    active ``user_assigns``. No active assignment means no role at all."""
    if is_unrestricted(user):
        return {RoleEnum.SUPER_ADMIN}
    assignments = getattr(user, "active_assignments", [])
    return {
        _ASSIGNMENT_NAME_TO_ROLE_ENUM[a.role.name]
        for a in assignments
        if a.role is not None and a.role.name in _ASSIGNMENT_NAME_TO_ROLE_ENUM
    }


def is_manager(user: User) -> bool:
    return bool(effective_role_enums(user) & set(MANAGERS))


def has_role(user: User, *roles: RoleEnum) -> bool:
    return bool(effective_role_enums(user) & set(roles))


def is_only_boy(user: User) -> bool:
    """True when the login holds the BOY role and nothing from STAFF."""
    roles = effective_role_enums(user)
    return RoleEnum.USER in roles and not (roles & set(STAFF))


# ============================================================ tenancy


def my_church_ids(user: User) -> list[int] | None:
    """Churches this login may touch; ``None`` means every church."""
    if is_unrestricted(user):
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

    if is_unrestricted(user):
        selected = getattr(user, "selected_church_id", None)
        if requested_church_id is not None:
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
        if person is not None and person.church_id is not None:
            return person.church_id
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
    class_ids = {
        a.class_id for a in user_active_assignments(db, user) if a.class_id is not None
    }
    return next(iter(class_ids)) if len(class_ids) == 1 else None


def my_class_ids(db: Session, user: User) -> list[int] | None:
    """Every class this login may access (``None`` = all)."""
    if is_unrestricted(user):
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

    if RoleEnum.ABONA in effective_role_enums(user):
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
    if not has_role(user, *roles):
        deny("You do not have permission to perform this operation.")


def ensure_manager(user: User) -> None:
    if not is_manager(user):
        deny("Only a manager can do that.")


def ensure_staff(user: User) -> None:
    if is_unrestricted(user):
        return
    if not has_role(user, *STAFF):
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
    if is_unrestricted(user):
        return
    if person.id == user.person_id:
        return
    if is_only_boy(user):
        deny("You can only view your own record.")
    if RoleEnum.ABONA in effective_role_enums(user):
        return
    mine = my_class_ids(db, user) or []
    has_shared_class = (
        db.query(UserAssignment.id)
        .filter(
            UserAssignment.person_id == person.id,
            UserAssignment.church_id == person.church_id,
            UserAssignment.class_id.in_(mine or [-1]),
        )
        .first()
        is not None
    )
    if not has_shared_class:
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

    Never falls back to ``MIN(id)`` / ``LIMIT 1``: if several assignments still
    match after role priority, raises 400 asking for the explicit assignment id.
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

    def _fail(detail: str) -> None:
        if required:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)

    if user.person_id is None:
        _fail("Your account is not linked to a person assignment in this church.")
        return None

    candidates = user_active_assignments(
        db, user, role_names=allowed_roles, church_id=church_id
    )
    if not candidates:
        _fail("You have no active assignment in this church.")
        return None

    if class_id is not None:
        class_exact = [c for c in candidates if c.class_id == class_id]
        if class_exact:
            candidates = class_exact
        else:
            candidates = [
                c
                for c in candidates
                if c.class_id is None
                and c.role is not None
                and c.role.name in ("ABONA", "GENERAL_ADMIN")
            ]
        if not candidates:
            _fail("You have no active assignment matching that class.")
            return None

    if len(candidates) == 1:
        return candidates[0]

    for role_name in allowed_roles:
        by_role = [c for c in candidates if c.role is not None and c.role.name == role_name]
        if len(by_role) == 1:
            return by_role[0]

    _fail("Multiple active assignments match; specify the assignment id explicitly.")
    return None


# ================================================== assignment lookups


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


def person_ids_for_assignments(
    db: Session, assignment_ids: Iterable[int]
) -> list[int]:
    """Distinct person ids behind a set of assignments."""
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


def assignment_person_map(
    db: Session, assignment_ids: Iterable[int]
) -> dict[int, int]:
    """``assignment_id -> person_id``."""
    return {a_id: row.person_id for a_id, row in assignment_rows(db, assignment_ids).items()}


def person_assignment_map(
    db: Session,
    person_ids: Iterable[int],
    *,
    role_names: Iterable[str] | None = None,
    class_id: int | None = None,
    church_id: int | None = None,
) -> dict[int, int]:
    """``person_id -> assignment_id`` (active only).

    When a person holds several matching assignments the lowest id wins;
    callers that need a specific class must pass ``class_id``.
    """
    ids = {int(p) for p in person_ids if p is not None}
    if not ids:
        return {}
    query = db.query(UserAssignment).filter(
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


# ================================================ groups / follow-ups


def group_owner_map(db: Session) -> dict[int, int]:
    """``boy_assignment_id -> teacher_assignment_id`` for every group row."""
    return {
        boy_a: teacher_a
        for boy_a, teacher_a in db.query(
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

# ============================ dashboard / shape helpers ============================


def person_id_for_user(db: Session, user: User) -> int | None:
    return user.person_id


def ensure_person_in_scope(db: Session, user: User, person: Person) -> None:
    ensure_person_access(db, user, person)


def assignment_ids_for_boys(
    db: Session,
    person_ids: Iterable[int],
    class_id: int | None = None,
    role_name: str | None = "BOY",
    *,
    church_id: int | None = None,
) -> list[int]:
    return assignment_ids_for_people(
        db,
        person_ids,
        role_names=(role_name,) if role_name else PARTICIPANT_ASSIGNMENT_ROLES,
        class_id=class_id,
        church_id=church_id,
    )


def assignment_ids_for_teachers(
    db: Session,
    person_ids: Iterable[int],
    class_id: int | None = None,
    role_name: str | None = None,
    *,
    church_id: int | None = None,
) -> list[int]:
    return assignment_ids_for_people(
        db,
        person_ids,
        role_names=(role_name,) if role_name else SERVANT_ASSIGNMENT_ROLES,
        class_id=class_id,
        church_id=church_id,
    )


def boy_ids_for_persons(
    db: Session,
    person_ids: Iterable[int],
    class_id: int | None = None,
    *,
    church_id: int | None = None,
) -> dict[int, int]:
    """``person_id -> BOY assignment id`` (lowest id wins; pass class_id if it matters)."""
    return person_assignment_map(
        db,
        person_ids,
        role_names=PARTICIPANT_ASSIGNMENT_ROLES,
        class_id=class_id,
        church_id=church_id,
    )


def group_boy_ids_for_teacher(
    db: Session, teacher_assignment_ids: int | Iterable[int]
) -> set[int]:
    """BOY assignment ids in one or more servants' follow-up groups."""
    if isinstance(teacher_assignment_ids, int):
        teacher_assignment_ids = [teacher_assignment_ids]
    ids = {int(t) for t in teacher_assignment_ids if t is not None}
    if not ids:
        return set()
    return {
        int(row[0])
        for row in db.query(Group.boy_assignment_id)
        .filter(Group.teacher_assignment_id.in_(ids))
        .all()
    }


def ensure_boy_access(db: Session, user: User, assignment: UserAssignment) -> None:
    """403 unless ``user`` may read this BOY assignment (the "boy" of the new schema)."""
    ensure_my_church(db, user, assignment.church_id)
    if is_unrestricted(user):
        return
    if assignment.person_id == user.person_id:
        return
    if is_only_boy(user):
        deny("You can only view your own record.")
    ensure_staff(user)
    if RoleEnum.ABONA in effective_role_enums(user):
        return
    if assignment.class_id not in (my_class_ids(db, user) or []):
        deny("You do not have access to that boy.")

def ensure_teacher_access(db: Session, user: User, assignment: UserAssignment) -> None:
    """403 unless ``user`` may read this servant assignment (a plain teacher sees only himself)."""
    ensure_my_church(db, user, assignment.church_id)
    if is_unrestricted(user):
        return
    if assignment.person_id == user.person_id:
        return
    if is_only_boy(user):
        deny("You can only view your own record.")
    ensure_staff(user)
    if not is_manager(user):
        deny("You can only view your own record.")
    if RoleEnum.ABONA in effective_role_enums(user):
        return
    if assignment.class_id not in (my_class_ids(db, user) or []):
        deny("You do not have access to that servant.")


def _scope_assignments_by_role(
    db: Session, query: Query, user: User, role_names: Iterable[str]
) -> Query:
    """``query`` must be ``db.query(UserAssignment)``; returns active rows of those
    roles inside the caller's church/class scope (person is eager-loaded)."""
    query = (
        scope_church(query, UserAssignment, user)
        .join(Role, UserAssignment.role_id == Role.id)
        .options(joinedload(UserAssignment.person))
        .filter(
            Role.name.in_(list(role_names)),
            UserAssignment.is_active.is_(True),
        )
    )
    if is_only_boy(user):
        return query.filter(UserAssignment.person_id == (user.person_id or -1))
    ensure_staff(user)
    class_ids = my_class_ids(db, user)
    if class_ids is None:
        return query
    return query.filter(UserAssignment.class_id.in_(class_ids or [-1]))


def scope_boys(db: Session, query: Query, user: User) -> Query:
    """BOY assignments the login may see. Use: ``scope_boys(db, db.query(UserAssignment), user)``."""
    return _scope_assignments_by_role(db, query, user, PARTICIPANT_ASSIGNMENT_ROLES)


def scope_teachers(db: Session, query: Query, user: User) -> Query:
    """TEACHER/ADMIN assignments the login may see (a plain teacher sees only his own)."""
    query = _scope_assignments_by_role(db, query, user, SERVANT_ASSIGNMENT_ROLES)
    roles = effective_role_enums(user)
    if not (roles & {RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.ABONA, RoleEnum.SUPER_ADMIN}):
        query = query.filter(UserAssignment.person_id == (user.person_id or -1))
    return query


_AR_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")  # تشكيل + تطويل
_AR_FOLD = str.maketrans(
    {"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ة": "ه"}
)

def normalise(value: Any) -> str:
    """Search key with Arabic spelling folded (alef/ya/ta-marbuta variants,
    diacritics, tatweel, extra spaces, case)."""
    if value is None:
        return ""
    text = _AR_MARKS.sub("", str(value)).translate(_AR_FOLD)
    return " ".join(text.split()).lower()
    
def assignment_ids_for_boys(
    db: Session,
    person_ids: Iterable[int],
    class_id: int | None = None,
    role_name: str | None = "BOY",
    *,
    church_id: int | None = None,
) -> list[int]:
    """BOY assignment ids for the given people. ``role_name`` kept for old callers."""
    return assignment_ids_for_people(
        db,
        person_ids,
        role_names=(role_name,) if role_name else PARTICIPANT_ASSIGNMENT_ROLES,
        class_id=class_id,
        church_id=church_id,
    )

def boy_ids_for_persons(
    db: Session,
    person_ids: Iterable[int],
    class_id: int | None = None,
    *,
    church_id: int | None = None,
) -> dict[int, int]:
    """``person_id -> BOY assignment id`` (the boy id of the new schema).

    Only active BOY assignments count. When a person holds several (one per
    class) the lowest id wins, so pass ``class_id`` when it matters.
    """
    return person_assignment_map(
        db,
        person_ids,
        role_names=PARTICIPANT_ASSIGNMENT_ROLES,
        class_id=class_id,
        church_id=church_id,
    )


def person_id_for_user(db: Session, user: User) -> int | None:
    """Person linked to this login. ``db`` is unused; kept for old callers."""
    return user.person_id





def group_boy_ids_for_teacher(
    db: Session, teacher_assignment_ids: int | Iterable[int]
) -> set[int]:
    """BOY assignment ids (the "boy ids" of the new schema) in one or more
    servants' follow-up groups. Accepts a single teacher assignment id or many."""
    if isinstance(teacher_assignment_ids, int):
        teacher_assignment_ids = [teacher_assignment_ids]
    ids = {int(t) for t in teacher_assignment_ids if t is not None}
    if not ids:
        return set()
    return {
        int(row[0])
        for row in db.query(Group.boy_assignment_id)
        .filter(Group.teacher_assignment_id.in_(ids))
        .all()
    }




# =========================================================== query scopes







def _scope_persons_by_assignment(
    db: Session,
    query: Query,
    user: User,
    *,
    role_names: Iterable[str] | None = None,
    class_id: int | None = None,
    include_unassigned: bool = False,
) -> Query:
    """Person rows with an active assignment matching role/class and caller scope.

    ``include_unassigned`` also keeps people who hold no active assignment in
    this church. The directory creates the person first and his assignment
    right after, so the new row has to stay readable in between (and remain
    findable if the assignment step is abandoned).
    """
    query = scope_church(query, Person, user)
    if is_only_boy(user):
        return query.filter(Person.id == (user.person_id or -1))

    ensure_staff(user)
    if class_id is not None:
        ensure_my_class(db, user, class_id)

    mine = my_class_ids(db, user)
    class_restricted = mine is not None and RoleEnum.ABONA not in effective_role_enums(user)
    if (
        role_names is None
        and class_id is None
        and not class_restricted
        and not include_unassigned
    ):
        return query

    sub = db.query(UserAssignment.person_id).filter(UserAssignment.is_active.is_(True))
    church_ids = my_church_ids(user)
    if church_ids is not None:
        sub = sub.filter(UserAssignment.church_id.in_(church_ids))
    if role_names is not None:
        sub = sub.join(Role, UserAssignment.role_id == Role.id).filter(
            Role.name.in_(list(role_names))
        )
    if class_id is not None:
        sub = sub.filter(UserAssignment.class_id == class_id)
    elif class_restricted:
        sub = sub.filter(UserAssignment.class_id.in_(mine or [-1]))
    if not include_unassigned:
        return query.filter(Person.id.in_(sub))

    # Nobody has assigned this person yet: he belongs to no class, so the
    # class cut above would hide him from the very directory that just made him.
    assigned = db.query(UserAssignment.person_id).filter(
        UserAssignment.is_active.is_(True)
    )
    if church_ids is not None:
        assigned = assigned.filter(UserAssignment.church_id.in_(church_ids))
    return query.filter(or_(Person.id.in_(sub), ~Person.id.in_(assigned)))


def scope_persons(
    db: Session,
    query: Query,
    user: User,
    *,
    class_id: int | None = None,
    role_name: str | None = None,
) -> Query:
    return _scope_persons_by_assignment(
        db,
        query,
        user,
        role_names=(role_name,) if role_name else None,
        class_id=class_id,
        include_unassigned=role_name is None,
    )


def scope_participant_persons(
    db: Session, query: Query, user: User, *, class_id: int | None = None
) -> Query:
    """Persons holding a BOY assignment this login may see."""
    return _scope_persons_by_assignment(
        db, query, user, role_names=PARTICIPANT_ASSIGNMENT_ROLES, class_id=class_id
    )


def scope_servant_persons(
    db: Session, query: Query, user: User, *, class_id: int | None = None
) -> Query:
    """Persons holding a TEACHER/ADMIN assignment this login may see."""
    return _scope_persons_by_assignment(
        db, query, user, role_names=SERVANT_ASSIGNMENT_ROLES, class_id=class_id
    )


def scope_classes(db: Session, query: Query, model, user: User) -> Query:
    query = scope_church(query, model, user)
    class_ids = my_class_ids(db, user)
    return query if class_ids is None else query.filter(model.class_id.in_(class_ids))


def scope_assignments(db: Session, query: Query, user: User) -> Query:
    if is_only_boy(user):
        return scope_church(query, UserAssignment, user).filter(
            UserAssignment.person_id == (user.person_id or -1)
        )
    ensure_staff(user)
    if is_unrestricted(user) or RoleEnum.ABONA in effective_role_enums(user):
        return scope_church(query, UserAssignment, user)
    return scope_classes(db, query, UserAssignment, user)


def scope_visit_assignments(
    db: Session,
    query: Query,
    user: User,
    *,
    church_id: int | None = None,
) -> Query:
    """Keep visit assignment queries inside the caller's selected church."""
    query = scope_church(query, UserAssignment, user)
    if church_id is not None:
        query = query.filter(UserAssignment.church_id == church_id)
    return query


def scope_visit_persons(
    db: Session,
    query: Query,
    user: User,
    *,
    church_id: int | None = None,
) -> Query:
    """Keep visit person lookups in the church chosen for this operation."""
    query = scope_church(query, Person, user)
    if church_id is not None:
        query = query.filter(Person.church_id == church_id)
    return query


def my_father_assignment(db: Session, user: User) -> UserAssignment | None:
    """The caller's active ABONA assignment in their current church."""
    if user.person_id is None or is_unrestricted(user):
        return None
    church_id = (
        getattr(user, "selected_church_id", None)
        if is_unrestricted(user)
        else user.church_id
    )
    if church_id is None:
        return None
    return (
        db.query(UserAssignment)
        .join(Role, Role.id == UserAssignment.role_id)
        .filter(
            UserAssignment.person_id == user.person_id,
            UserAssignment.church_id == church_id,
            UserAssignment.is_active.is_(True),
            Role.name == "ABONA",
        )
        .order_by(UserAssignment.id)
        .first()
    )


def is_assistant(
    db: Session, user: User, church_id: int | None = None
) -> bool:
    """Whether the caller holds an active assistant assignment in this church."""
    if user.person_id is None:
        return False
    target_church = church_id
    if target_church is None:
        target_church = (
            getattr(user, "selected_church_id", None)
            if is_unrestricted(user)
            else user.church_id
        )
    if target_church is None:
        return False
    return (
        db.query(UserAssignment.id)
        .join(Role, Role.id == UserAssignment.role_id)
        .filter(
            UserAssignment.person_id == user.person_id,
            UserAssignment.church_id == target_church,
            UserAssignment.is_active.is_(True),
            Role.name == "ASSEST",
        )
        .first()
        is not None
    )


def ensure_visit_staff(
    db: Session, user: User, church_id: int | None = None
) -> None:
    """Allow an Abona, church assistant, or super-admin for the selected church."""
    target_church = church_id
    if target_church is None:
        target_church = (
            getattr(user, "selected_church_id", None)
            if is_unrestricted(user)
            else user.church_id
        )
    if target_church is None and is_unrestricted(user):
        target_church = default_church_id(db)
    if target_church is None:
        deny("اختار الكنيسة أولًا.", status.HTTP_403_FORBIDDEN)
    ensure_my_church(db, user, target_church)
    if is_unrestricted(user):
        return
    if my_father_assignment(db, user) is not None or is_assistant(
        db, user, target_church
    ):
        return
    deny("المتاح لأبونا أو السكرتارية فقط.")


def ensure_father(
    db: Session, user: User, father_assignment_id: int | None = None
) -> UserAssignment:
    """Require the caller's own active Abona assignment."""
    assignment = my_father_assignment(db, user)
    if assignment is None or (
        father_assignment_id is not None
        and assignment.id != father_assignment_id
    ):
        deny("تسجيل الاعتراف متاح لأبونا صاحب التعيين فقط.")
    return assignment


def _inventory_church_id(
    db: Session, user: User, church_id: int | None = None
) -> int | None:
    if church_id is not None:
        return int(church_id)
    if is_unrestricted(user):
        selected = getattr(user, "selected_church_id", None)
        # The platform owner is not tied to one church and the inventory
        # screens have no church picker: fall back to the default tenant
        # instead of blocking him with "اختار الكنيسة أولًا".
        return int(selected) if selected is not None else default_church_id(db)
    return int(user.church_id) if user.church_id is not None else None


def is_inventory_staff(
    db: Session, user: User, church_id: int | None = None
) -> bool:
    """Whether this login has an active inventory assignment in the church."""
    target_church = _inventory_church_id(db, user, church_id)
    if target_church is None:
        return False
    if is_unrestricted(user):
        ensure_my_church(db, user, target_church)
        return True
    if user.person_id is None:
        return False
    query = scope_church(db.query(UserAssignment.id), UserAssignment, user)
    return (
        query.join(Role, Role.id == UserAssignment.role_id)
        .filter(
            UserAssignment.person_id == user.person_id,
            UserAssignment.church_id == target_church,
            UserAssignment.is_active.is_(True),
            Role.name == "inventory_assistant",
        )
        .first()
        is not None
    )


def ensure_inventory_staff(
    db: Session, user: User, church_id: int | None = None
) -> None:
    """Require inventory staff or super-admin access to the selected church."""
    target_church = _inventory_church_id(db, user, church_id)
    if target_church is None:
        deny("اختار الكنيسة أولًا.")
    ensure_my_church(db, user, target_church)
    if not is_inventory_staff(db, user, target_church):
        deny("إدارة مخزن وسائل الإيضاح متاحة لخادم المخزن فقط.")


# ================================================================ lessons


LESSON_WRITERS = (RoleEnum.GENERAL_ADMIN, RoleEnum.SUPER_ADMIN)


def ensure_lesson_writer(user: User) -> None:
    """مكتبة الفقرات (ثابتة/متحركة) لأمين المرحلة أو مالك المنصة فقط."""
    if not (is_unrestricted(user) or has_role(user, RoleEnum.GENERAL_ADMIN)):
        deny("إدارة مكتبة الفقرات متاحة لأمين المرحلة أو مالك المنصة.")


def ensure_lesson_reader(user: User) -> None:
    """قراءة مكتبة الفقرات لأمين المرحلة أو مالك المنصة أو أبونا."""
    if is_unrestricted(user):
        return
    if has_role(user, RoleEnum.GENERAL_ADMIN, RoleEnum.ABONA):
        return
    deny("مكتبة الفقرات متاحة لأمين المرحلة أو أبونا.")


def lesson_class(db: Session, user: User, class_id: int | None) -> SchoolClass:
    """فصل داخل نطاق الكنيسة، وأي حاجة برّاه = 404."""
    klass = db.get(SchoolClass, class_id) if class_id is not None else None
    if klass is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="الفصل غير موجود."
        )
    if is_unrestricted(user):
        selected = getattr(user, "selected_church_id", None)
        if selected is not None and klass.church_id != int(selected):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="الفصل غير موجود."
            )
        return klass
    if user.church_id is None or klass.church_id != user.church_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="الفصل غير موجود."
        )
    return klass


def _is_class_amin(user: User, class_id: int) -> bool:
    return any(
        assignment.class_id == class_id
        and assignment.is_active
        and assignment.role is not None
        and assignment.role.name == "ADMIN"
        for assignment in (getattr(user, "active_assignments", None) or [])
    )


def ensure_class_planner(db: Session, user: User, class_id: int) -> None:
    """تعديل خطة فصل: أمين الفصل لفصله، أمين المرحلة لفصوله، أو مالك المنصة."""
    lesson_class(db, user, class_id)
    if is_unrestricted(user):
        return
    if RoleEnum.GENERAL_ADMIN in effective_role_enums(user) and class_id in (
        user.managed_class_ids or []
    ):
        return
    if RoleEnum.ADMIN in effective_role_enums(user) and _is_class_amin(
        user, class_id
    ):
        return
    deny("تعديل خطة الفقرات متاح لأمين الفصل أو أمين المرحلة.")


def can_see_class_plan(db: Session, user: User, class_id: int) -> None:
    """قراءة خطة فصل: المخططون وأبونا الكنيسة."""
    lesson_class(db, user, class_id)
    if is_unrestricted(user):
        return
    if RoleEnum.ABONA in effective_role_enums(user):
        return
    if RoleEnum.GENERAL_ADMIN in effective_role_enums(user) and class_id in (
        user.managed_class_ids or []
    ):
        return
    if RoleEnum.ADMIN in effective_role_enums(user) and _is_class_amin(
        user, class_id
    ):
        return
    deny("خطة الفقرات متاحة لأمين الفصل أو المرحلة أو أبونا.")


def ensure_inventory_reader(
    db: Session, user: User, church_id: int | None = None
) -> None:
    """Allow every active church role except BOY to use the inventory catalog."""
    target_church = _inventory_church_id(db, user, church_id)
    if target_church is None:
        deny("اختار الكنيسة أولًا.")
    ensure_my_church(db, user, target_church)
    if is_unrestricted(user):
        return
    if user.person_id is None:
        deny("مخزن وسائل الإيضاح متاح لأعضاء الكنيسة فقط.")
    query = scope_church(db.query(UserAssignment.id), UserAssignment, user)
    can_read = (
        query.join(Role, Role.id == UserAssignment.role_id)
        .filter(
            UserAssignment.person_id == user.person_id,
            UserAssignment.church_id == target_church,
            UserAssignment.is_active.is_(True),
            Role.name != "BOY",
        )
        .first()
        is not None
    )
    if not can_read:
        deny("الأولاد لا يمكنهم الدخول إلى مخزن وسائل الإيضاح.")


def scope_attendance(db: Session, query: Query, user: User) -> Query:
    query = scope_church(query, Attend, user)
    if is_only_boy(user):
        ids = assignment_ids_for_person(
            db, user.person_id, church_id=user.church_id, role_names=("BOY",)
        )
        return query.filter(Attend.user_assignment_id.in_(ids or [-1]))
    class_ids = my_class_ids(db, user)
    return query if class_ids is None else query.filter(Attend.class_id.in_(class_ids))


def scope_follow_ups(db: Session, query: Query, user: User) -> Query:
    query = scope_church(query, FollowUp, user)
    if is_unrestricted(user):
        return query
    roles = effective_role_enums(user)
    if is_only_boy(user):
        ids = assignment_ids_for_person(
            db, user.person_id, church_id=user.church_id, role_names=("BOY",)
        )
        return query.filter(FollowUp.boy_assignment_id.in_(ids or [-1]))
    if not (roles & {RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN, RoleEnum.ABONA}):
        # Plain teacher: only the follow-ups they recorded themselves.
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
            or_(FollowUp.class_id.in_(class_ids or [-1]), FollowUp.class_id.is_(None))
        )
    return query.filter(FollowUp.class_id.in_(class_ids or [-1]))


def scope_checks(db: Session, query: Query, user: User) -> Query:
    ensure_roles(user, *REVIEWERS)
    query = scope_church(query, TeacherCheck, user)
    if is_unrestricted(user):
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
    query = scope_church(query, User, user)
    if is_unrestricted(user):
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


# ================================================================== teams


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
        .filter(TeamAssignment.team_id == team.id)
        .all()
    )

    def _persons(*roles: str) -> list[int]:
        return list(dict.fromkeys(int(p) for _, p, r in rows if r in roles))

    return TeamScope(
        team_id=team.id,
        church_id=team.church_id,
        class_id=team.class_id,
        assignment_ids=[int(a) for a, _, _ in rows],
        boy_assignment_ids=[int(a) for a, _, r in rows if r == "BOY"],
        teacher_assignment_ids=[int(a) for a, _, r in rows if r in SERVANT_ASSIGNMENT_ROLES],
        person_ids=list(dict.fromkeys(int(p) for _, p, _ in rows)),
        boy_person_ids=_persons("BOY"),
        teacher_person_ids=_persons(*SERVANT_ASSIGNMENT_ROLES),
    )


# ======================================================== write guards


def ensure_person_writer(user: User) -> None:
    if is_only_boy(user):
        deny("إضافة بيانات الأشخاص للخادم أو أمين الفصل فأعلى.")


def ensure_person_editor(user: User, person: Person) -> None:
    if is_only_boy(user) and user.person_id == person.id:
        return
    ensure_person_writer(user)


def ensure_assignment_writer(user: User) -> None:
    if not is_manager(user):
        deny("إدارة التعيينات لأمين الفصل فأعلى.")


def ensure_assignment_scope(user: User, class_id: int | None) -> None:
    ensure_assignment_writer(user)
    if (
        class_id is None
        and not is_unrestricted(user)
        and RoleEnum.ABONA not in effective_role_enums(user)
    ):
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
        person_q = db.query(Person).filter(or_(Person.phone == p, Person.phone_2 == p))
        if exclude_person_id is not None:
            person_q = person_q.filter(Person.id != exclude_person_id)

        if user_q.first() is not None or person_q.first() is not None:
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


# ==================================================== assignment writes


_ROLE_ENUM_TO_ASSIGNMENT_NAME: dict[RoleEnum, str] = {
    role: name for name, role in _ASSIGNMENT_NAME_TO_ROLE_ENUM.items()
}


def role_name_for_enum(role: RoleEnum) -> str | None:
    """``RoleEnum`` -> ``roles.name`` (``None`` for SUPER_ADMIN: no assignment)."""
    return _ROLE_ENUM_TO_ASSIGNMENT_NAME.get(role)


def role_by_name(db: Session, name: str) -> Role:
    """A row of the fixed ``roles`` table (never created on demand)."""
    role = db.query(Role).filter(Role.name == name).first()
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Role {name} is missing from the roles table.",
        )
    return role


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
    """Deactivate class assignments a person is no longer answerable for."""
    role = role_by_name(db, role_name)
    keep = set(keep_class_ids)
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


# ====================================================== confession visits


def my_father_assignment(
    db: Session, user: User, *, church_id: int | None = None
) -> UserAssignment | None:
    """The active ``ABONA`` assignment this login holds in the working church.

    There is no ``fathers`` table: a father is a person with an active
    ``ABONA`` row in ``user_assigns``, and ``father_id`` on the wire is that
    row's id (the same convention as ``boy_id`` / ``teacher_id``).
    """
    rows = user_active_assignments(db, user, role_names=("ABONA",), church_id=church_id)
    return rows[0] if rows else None


def is_assistant(user: User) -> bool:
    """The secretary (سكرتارية) account that books and confirms appointments."""
    return has_role(user, RoleEnum.ASSISTANT)


def ensure_visit_staff(db: Session, user: User) -> None:
    """403 unless the login is a father, a secretary, or the platform owner."""
    if is_unrestricted(user):
        return
    if is_assistant(user) or my_father_assignment(db, user) is not None:
        return
    deny("الاعترافات ومواظبتها متاحة لأبونا أو السكرتارية.")


def ensure_father(db: Session, user: User) -> UserAssignment:
    """The calling father's own assignment, or 403."""
    assignment = my_father_assignment(db, user)
    if assignment is None:
        deny("الدخول ده لأبونا بس.")
    return assignment