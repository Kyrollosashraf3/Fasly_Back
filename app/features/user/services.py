"""Login accounts - phone + password + role, nothing else.

A number is registered by an administrator (or imported from a sheet) with
``password_hash = NULL``; the owner then picks his password from ``/auth/signup``.
That single rule is what ``pending_signup`` means everywhere in the app.

Who a login *is* lives in ``persons``; what he may do lives in ``user_assigns``.
The account only points at its person (``users.person_id``) and every role
other than SUPER_ADMIN is materialised as active assignments.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, joinedload

from app.core.auth.security import get_password_hash
from app.core.data.base import BaseService
from app.core.data.common import (
    bulk_create,
    commit,
    deactivate_role_assignments,
    deny,
    ensure_assignment,
    ensure_manager,
    ensure_my_church,
    ensure_my_class,
    ensure_phone_free,
    ensure_unique,
    get_or_404,
    has_role,
    is_manager,
    is_unrestricted,
    normalise_name,
    normalise_phone,
    role_name_for_enum,
    scope_users,
    target_church_id,
    user_active_assignments,
)
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.features.user.schemas.user import UserCreate, UserImportRow, UserUpdate
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum

#: Roles an import sheet may create (they all hang off a single class).
SERVANT_ROLES = (RoleEnum.TEACHER, RoleEnum.ADMIN)
IMPORT_ROLES = (*SERVANT_ROLES, RoleEnum.USER)


def get_user_by_phone(db, phone: str):
    return db.query(User).filter(User.phone == normalise_phone(phone)).first()


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


class UserService(BaseService):
    """read : super_admin all | managers the accounts of their scope | others own
    write: managers only (granting GENERAL_ADMIN / ABONA / SUPER_ADMIN: platform owner)
    """

    def query(self) -> Query:
        return scope_users(
            self.db,
            self.db.query(User).options(
                joinedload(User.person)
                .joinedload(Person.assignments)
                .joinedload(UserAssignment.role),
                joinedload(User.person)
                .joinedload(Person.assignments)
                .joinedload(UserAssignment.class_),
            ),
            self.user,
        )

    def list_users(self) -> list[User]:
        return self.query().order_by(User.phone).all()

    def get_user(self, user_id: int) -> User:
        user = self.query().filter(User.id == user_id).first()
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User {user_id} not found.",
            )
        return user

    # ----------------------------------------------------------------- write
    def create_user(self, data: UserCreate) -> User:
        ensure_manager(self.user)
        self._ensure_can_grant(data.role)
        ensure_unique(self.db, User, "phone", data.phone, label="Account")
        ensure_phone_free(
            self.db,
            phone=data.phone,
            exclude_person_id=data.person_id,
            label="Account",
        )

        person = self._load_person(data.person_id) if data.person_id else None
        church_id = target_church_id(
            self.db, self.user, data.church_id, person=person
        )
        if person is None:
            # No directory row yet (for example a church amin): create one so
            # the login and its assignments have something to hang off.
            person = Person(church_id=church_id, full_name=data.phone, phone=data.phone)
            self.db.add(person)
            self.db.flush()

        user = User(
            phone=data.phone,
            # no password yet = the owner sets it himself from /auth/signup
            password_hash=get_password_hash(data.password) if data.password else None,
            role=data.role,
            church_id=church_id,
            person_id=person.id,
        )
        self.db.add(user)
        self.db.flush()
        self._sync_assignments(user, class_ids=list(data.class_ids) or None)
        commit(self.db, f"User create phone={data.phone} role={data.role.value}")
        return user

    def assign_classes(self, user: User, class_ids: list[int]) -> None:
        """Replace the classes this stage amin answers for.

        Only the platform owner or the church amin may hand out a group of
        classes - otherwise a stage amin could widen his own scope. Rows are
        written through the session, not committed here.
        """
        if not has_role(self.user, RoleEnum.SUPER_ADMIN, RoleEnum.ABONA):
            deny("Only the church amin can choose a stage amin's classes.")
        ensure_my_church(self.db, self.user, user.church_id)
        wanted = list(dict.fromkeys(int(class_id) for class_id in class_ids))
        for class_id in wanted:
            get_or_404(self.db, SchoolClass, class_id, "Class")
        self._sync_assignments(user, class_ids=wanted)

    def set_managed_classes(self, user_id: int, class_ids: list[int]) -> User:
        """``PUT /auth/users/{id}/classes`` - the stage amin's whole class list."""
        user = self.get_user(user_id)
        if user.role != RoleEnum.GENERAL_ADMIN:
            raise _bad_request(f"Account {user_id} is not a stage amin.")
        self.assign_classes(user, class_ids)
        commit(self.db, f"Stage amin id={user_id} classes={len(class_ids)}")
        return user

    def update_user(self, user_id: int, data: UserUpdate) -> User:
        user = self.get_user(user_id)
        fields = data.model_dump(exclude_unset=True)
        password = fields.pop("password", None)

        if not is_manager(self.user):
            return self._reset_own_password(user, fields, password)

        old_role, old_church = user.role, user.church_id
        new_role = fields.get("role", old_role)
        person_id = fields.get("person_id", user.person_id)

        if old_role == RoleEnum.SUPER_ADMIN:
            self._ensure_can_grant(RoleEnum.SUPER_ADMIN)
        if "role" in fields:
            self._ensure_can_grant(new_role, old_role)
        if new_role != RoleEnum.SUPER_ADMIN and person_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Every account except a super admin must be linked to a person.",
            )
        if "person_id" in fields and person_id is not None and person_id != user.person_id:
            self._load_person(person_id, exclude_user_id=user.id)

        role_changed = new_role != old_role
        old_name = role_name_for_enum(old_role)
        # Captured before anything moves: a role change inherits these classes.
        old_classes = (
            self._current_class_ids(user, old_name)
            if role_changed and old_name is not None
            else []
        )

        if "phone" in fields:
            ensure_unique(
                self.db, User, "phone", fields["phone"], exclude_id=user_id,
                label="Account",
            )
            ensure_phone_free(
                self.db,
                phone=fields["phone"],
                exclude_person_id=person_id,
                exclude_user_id=user_id,
                label="Account",
            )
            user.phone = fields["phone"]
        if "role" in fields:
            user.role = new_role
        if "person_id" in fields:
            user.person_id = person_id
        church_changed = False
        if "church_id" in fields and fields["church_id"] != user.church_id:
            if not is_unrestricted(self.user):
                deny("Only the platform owner can move an account between churches.")
            person = self.db.get(Person, person_id) if person_id is not None else None
            user.church_id = target_church_id(
                self.db, self.user, fields["church_id"], person=person
            )
            church_changed = True
        if password:
            user.password_hash = get_password_hash(password)

        if fields:
            self.db.flush()
            if (role_changed or church_changed) and user.person_id is not None:
                # Retire the previous role so the old scope cannot linger.
                if role_changed and old_name is not None and old_church is not None:
                    deactivate_role_assignments(
                        self.db,
                        person_id=user.person_id,
                        church_id=old_church,
                        role_name=old_name,
                        keep_class_ids=[],
                    )
                self._sync_assignments(user, inherit=old_classes)

        commit(self.db, f"User update id={user_id}")
        return user

    def delete_user(self, user_id: int) -> None:
        user = self.get_user(user_id)
        ensure_manager(self.user)
        if user.id == self.user.id:
            raise _bad_request("You cannot delete your own account.")
        self.db.delete(user)
        commit(self.db, f"User delete id={user_id}")

    # ---------------------------------------------------------------- import
    def add_list(self, items: list[UserImportRow]) -> dict:
        """Excel / CSV import of accounts.

        Each row is ``phone | class_name | name | role``. The servant named in
        the row is looked up in that class (created when missing); a boy must
        already exist. Checked once up front so a non-manager gets a single
        403 instead of one failure per row.
        """
        ensure_manager(self.user)
        return bulk_create(
            self._create_from_row, items, label="users", name_attr="phone"
        )

    # ------------------------------------------------------- self-service
    def _reset_own_password(
        self, user: User, fields: dict, password: str | None
    ) -> User:
        """A servant or a boy may reset *his own* password - and nothing else."""
        if user.id != self.user.id:
            deny("You do not have permission to perform this operation.")
        if fields:
            deny("Only an administrator can change that.")
        if not password:
            raise _bad_request("Nothing to update.")
        user.password_hash = get_password_hash(password)
        commit(self.db, f"User password reset id={user.id} (self)")
        return user

    # -------------------------------------------------------------- internals
    def _ensure_can_grant(
        self, role: RoleEnum, current: RoleEnum | None = None
    ) -> None:
        """SUPER_ADMIN, GENERAL_ADMIN and ABONA are granted by the platform owner only."""
        privileged = role == RoleEnum.SUPER_ADMIN or (
            role in (RoleEnum.GENERAL_ADMIN, RoleEnum.ABONA) and role != current
        )
        if privileged and not is_unrestricted(self.user):
            deny("Only the platform owner can grant that role.")

    def _load_person(
        self, person_id: int, exclude_user_id: int | None = None
    ) -> Person:
        """An in-scope person who does not have a login yet."""
        person = get_or_404(self.db, Person, person_id, "Person")
        ensure_my_church(self.db, self.user, person.church_id)
        query = self.db.query(User.id).filter(User.person_id == person_id)
        if exclude_user_id is not None:
            query = query.filter(User.id != exclude_user_id)
        if query.first() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="That person already has a login.",
            )
        return person

    def _current_class_ids(self, user: User, role_name: str | None) -> list[int]:
        """Classes the account's person already holds an active ``role_name`` in."""
        if role_name is None:
            return []
        rows = user_active_assignments(self.db, user, role_names=[role_name])
        return sorted({a.class_id for a in rows if a.class_id is not None})

    def _sync_assignments(
        self,
        user: User,
        *,
        class_ids: list[int] | None = None,
        inherit: list[int] | None = None,
    ) -> list[UserAssignment]:
        """Make the person's active assignments match the account's role.

        Classes come from, in order: ``class_ids`` (explicit), the assignments
        the person already holds for this role, ``inherit`` (the previous
        role's classes). ABONA is church-wide (no class). Anything else with
        no class at all is a 400 - never a guess.
        """
        if user.role == RoleEnum.SUPER_ADMIN:
            return []
        role_name = role_name_for_enum(user.role)
        if role_name is None or user.person_id is None or user.church_id is None:
            return []

        if user.role == RoleEnum.ABONA:
            wanted: list[int | None] = [None]
        else:
            if class_ids is not None:
                chosen = class_ids
            else:
                chosen = self._current_class_ids(user, role_name) or list(inherit or [])
            wanted = list(dict.fromkeys(chosen))
            if not wanted:
                raise _bad_request(
                    f"Choose at least one class for the {role_name} role."
                )
            for class_id in wanted:
                ensure_my_class(self.db, self.user, class_id)
                klass = self.db.get(SchoolClass, class_id)
                if klass is None or klass.church_id != user.church_id:
                    raise _bad_request("That class belongs to a different church.")

        rows = [
            ensure_assignment(
                self.db,
                person_id=user.person_id,
                church_id=user.church_id,
                role_name=role_name,
                class_id=class_id,
            )
            for class_id in wanted
        ]
        deactivate_role_assignments(
            self.db,
            person_id=user.person_id,
            church_id=user.church_id,
            role_name=role_name,
            keep_class_ids=wanted,
        )
        return rows

    # ----------------------------------------------------------- import rows
    def _create_from_row(self, row: UserImportRow) -> User:
        # Phone first: never leave a freshly created person behind when the
        # account itself cannot be written.
        if get_user_by_phone(self.db, row.phone) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"phone: '{row.phone}' already has an account.",
            )
        if row.role not in IMPORT_ROLES:
            raise _bad_request("An import row can only create a boy, a teacher or an admin.")
        try:
            person = (
                self._servant_for(row)
                if row.role in SERVANT_ROLES
                else self._boy_for(row)
            )
            return self.create_user(
                UserCreate(
                    phone=row.phone,
                    role=row.role,
                    person_id=person.id,
                    class_ids=[row.class_id],
                )
            )
        except HTTPException:
            self.db.rollback()
            raise

    def _find_in_class(
        self, row: UserImportRow, role_names: tuple[str, ...]
    ) -> tuple[SchoolClass, Person | None]:
        klass = get_or_404(self.db, SchoolClass, row.class_id, "Class")
        ensure_my_class(self.db, self.user, klass.id)
        wanted = normalise_name(row.name)
        people = (
            self.db.query(Person)
            .join(UserAssignment, UserAssignment.person_id == Person.id)
            .join(Role, Role.id == UserAssignment.role_id)
            .filter(
                Person.church_id == klass.church_id,
                UserAssignment.class_id == klass.id,
                UserAssignment.is_active.is_(True),
                Role.name.in_(role_names),
            )
            .distinct()
            .all()
        )
        for person in people:
            if normalise_name(person.full_name) == wanted:
                return klass, person
        return klass, None

    def _servant_for(self, row: UserImportRow) -> Person:
        """The servant named in the row; created (as a person) when new."""
        klass, person = self._find_in_class(row, ("TEACHER", "ADMIN"))
        if person is not None:
            return person
        person = Person(church_id=klass.church_id, full_name=row.name)
        self.db.add(person)
        self.db.flush()
        return person

    def _boy_for(self, row: UserImportRow) -> Person:
        """The boy named in the row - never invented, only looked up."""
        _, person = self._find_in_class(row, ("BOY",))
        if person is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    f"boy '{row.name}' is not in class '{row.class_name}' - "
                    "add him first, then re-upload this row."
                ),
            )
        return person


# ================================================================= signup
# Module-level on purpose: these two run before anyone is logged in, so they
# have no service (and no permission check) to hang off.


def signup_check(db, phone: str) -> dict:
    """Does this number belong to an account, and does it still need a password?"""
    user = get_user_by_phone(db, phone)
    if user is None:
        return {
            "exists": False,
            "needs_signup": False,
            "display_name": None,
            "role": None,
        }
    return {
        "exists": True,
        "needs_signup": user.pending_signup,
        "display_name": user.display_name,
        "role": user.role,
    }


def complete_signup(db, phone: str, password: str) -> User:
    """Set the password of a phone-registered account - the one step an
    administrator cannot do for him.

    404 unknown number, 409 the password is already set (signup happens once).
    """
    user = get_user_by_phone(db, phone)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No account is registered with that phone number.",
        )
    if not user.pending_signup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This number already has a password. Use login instead.",
        )
    user.password_hash = get_password_hash(password)
    commit(db, f"Signup phone={phone} user_id={user.id}")
    return user