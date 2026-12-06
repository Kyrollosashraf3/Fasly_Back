from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.models.enums import ROLE_ENUM_NAME, RoleEnum

TABLE = "users"


class User(Base):
    """Authentication accounts only: phone + password + primary role + person_id."""

    __tablename__ = TABLE
    __table_args__ = (
        CheckConstraint(
            "(role = 'super_admin' AND church_id IS NULL)"
            " OR (role <> 'super_admin' AND church_id IS NOT NULL AND person_id IS NOT NULL)",
            name="ck_users_role_person",
        ),
        Index(
            "uq_users_person_id",
            "person_id",
            unique=True,
            postgresql_where=text("person_id IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    phone = Column(String(20), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=True)
    role = Column(
        Enum(
            RoleEnum,
            name=ROLE_ENUM_NAME,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
    )
    person_id = Column(
        Integer,
        ForeignKey("persons.id", name="fk_users_person", ondelete="RESTRICT"),
        nullable=True,
    )
    # Transition columns kept while the legacy boys/teachers screens and the
    # historical data migration still speak in these ids. Authorization never
    # relies on them: scope comes from ``person_id`` + ``user_assigns``.
    teacher_id = Column(
        Integer,
        ForeignKey("teachers.id", name="fk_users_teacher", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    boy_id = Column(
        Integer,
        ForeignKey("boys.id", name="fk_users_boy", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    church = relationship("Church")
    person = relationship("Person", back_populates="user")
    teacher = relationship("Teacher", back_populates="user")
    boy = relationship("Boy", back_populates="user")
    attends = relationship("Attend", back_populates="recorder")
    teacher_checks = relationship("TeacherCheck", back_populates="recorder")
    follow_ups = relationship("FollowUp", back_populates="recorder")
    trips = relationship("Trip", back_populates="recorder")
    subscriptions = relationship("Subscription", back_populates="creator")
    task_values = relationship("TaskValue", back_populates="creator")

    @property
    def active_assignments(self) -> list:
        if self.person is None:
            return []
        return [
            assignment
            for assignment in self.person.assignments
            if assignment.is_active
            and (self.church_id is None or assignment.church_id == self.church_id)
        ]

    @property
    def managed_class_ids(self) -> list[int]:
        """Classes managed by this user via active GENERAL_ADMIN assignments."""
        return sorted(
            {
                assignment.class_id
                for assignment in self.active_assignments
                if assignment.role is not None
                and assignment.role.name == "GENERAL_ADMIN"
                and assignment.class_id is not None
            }
        )

    @property
    def assignment_roles(self) -> list[str]:
        return sorted(
            {
                assignment.role.name
                for assignment in self.active_assignments
                if assignment.role is not None
            }
        )

    @property
    def class_ids(self) -> list[int]:
        return sorted(
            {
                assignment.class_id
                for assignment in self.active_assignments
                if assignment.class_id is not None
            }
        )

    #: New name for the same scope, used by ``/auth/me`` clients.
    @property
    def accessible_class_ids(self) -> list[int]:
        return self.class_ids

    #: Names of every active assignment role (never the single ``role`` column).
    @property
    def available_roles(self) -> list[str]:
        return self.assignment_roles

    #: Flat, frontend-friendly assignment rows for ``/auth/me``.
    @property
    def assignments(self) -> list[dict]:
        rows: list[dict] = []
        for assignment in self.active_assignments:
            rows.append(
                {
                    "id": assignment.id,
                    "person_id": assignment.person_id,
                    "role_id": assignment.role_id,
                    "role_name": assignment.role.name
                    if assignment.role is not None
                    else None,
                    "church_id": assignment.church_id,
                    "class_id": assignment.class_id,
                    "class_name": assignment.class_.name
                    if assignment.class_ is not None
                    else None,
                    "is_active": assignment.is_active,
                }
            )
        return rows

    @property
    def display_name(self) -> str | None:
        if self.person is not None:
            return self.person.full_name
        if self.teacher is not None:
            return self.teacher.teacher_name
        if self.boy is not None:
            return self.boy.boy_name
        return None

    @property
    def handle(self) -> str:
        return self.phone

    @property
    def pending_signup(self) -> bool:
        return not self.password_hash

    def __repr__(self) -> str:
        return (
            f"<User id={self.id} phone={self.phone} role={self.role} "
            f"person_id={self.person_id}>"
        )
