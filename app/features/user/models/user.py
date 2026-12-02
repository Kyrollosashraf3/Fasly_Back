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
    """    Login accounts *only*: phone + password + role.

    The phone number is the only handle: an administrator registers the
    number (``POST /auth/users`` or the Excel import) and the owner picks
    his password himself from the signup screen. ``password_hash`` is NULL
    until then.

    Everything else (name, phone, class) is resolved through exactly one of
    the owner links - enforced by ``ck_users_role_owner`` - and an account may
    also point at a shared person row through ``person_id``:

        role=teacher | role=admin -> teacher_id   (class comes from teacher)
        role=user                 -> boy_id       (class comes from boy)
        role=general_admin          -> teacher_id   + that servant's classes
                                     (REQUIRED - the group lives in
                                     ``general_admin_classes.teacher_id``)
        role=super_admin          -> teacher_id optional, boy_id never
                                     (sees every class; teacher gives a name)
    """

    __tablename__ = TABLE
    __table_args__ = (
        CheckConstraint(
            "(role IN ('teacher', 'admin') AND teacher_id IS NOT NULL"
            " AND boy_id IS NULL AND church_id IS NOT NULL)"
            " OR (role = 'user' AND boy_id IS NOT NULL AND teacher_id IS NULL"
            " AND church_id IS NOT NULL)"
            " OR (role = 'general_admin' AND teacher_id IS NOT NULL"
            " AND boy_id IS NULL AND church_id IS NOT NULL)"
            " OR (role = 'abona' AND boy_id IS NULL AND church_id IS NOT NULL)"
            " OR (role = 'super_admin' AND boy_id IS NULL)",
            name="ck_users_role_owner",
        ),
        Index(
            "uq_users_person_id",
            "person_id",
            unique=True,
            postgresql_where=text("person_id IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    #: NULL only for the platform owner (super_admin), who sees all churches.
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
    teacher_id = Column(
        Integer,
        ForeignKey("teachers.id", ondelete="CASCADE"),
        nullable=True,
        unique=True,
        index=True,
    )
    boy_id = Column(
        Integer,
        ForeignKey("boys.id", ondelete="CASCADE"),
        nullable=True,
        unique=True,
        index=True,
    )
    #: Optional link to the shared person directory; one login per person.
    person_id = Column(
        Integer,
        ForeignKey("persons.id", name="fk_users_person"),
        nullable=True,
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
    teacher = relationship("Teacher", back_populates="user", uselist=False)
    boy = relationship("Boy", back_populates="user", uselist=False)
    person = relationship("Person")
    attends = relationship("Attend", back_populates="recorder")
    teacher_checks = relationship("TeacherCheck", back_populates="recorder")
    follow_ups = relationship("FollowUp", back_populates="recorder")
    trips = relationship("Trip", back_populates="recorder")
    subscriptions = relationship("Subscription", back_populates="creator")
    servant_trips = relationship("ServantTrip", back_populates="recorder")
    servant_trip_subscriptions = relationship(
        "ServantTripSubscription", back_populates="creator"
    )

    @property
    def managed_class_ids(self) -> list[int]:
        """The classes a stage amin answers for - empty for every other role.

        The rows hang off the linked servant, not off this login, so an
        unlinked account simply has none.
        """
        if self.teacher is None:
            return []
        return sorted(link.class_id for link in self.teacher.managed_classes)

    @property
    def display_name(self) -> str | None:
        """Name comes from the linked teacher, boy or shared person row."""
        if self.teacher is not None:
            return self.teacher.teacher_name
        if self.boy is not None:
            return self.boy.boy_name
        if self.person is not None:
            return self.person.full_name
        return None

    @property
    def handle(self) -> str:
        """The identifier this login answers to."""
        return self.phone

    @property
    def pending_signup(self) -> bool:
        """True while the account exists but no password was set yet."""
        return not self.password_hash

    def __repr__(self) -> str:
        return f"<User id={self.id} phone={self.phone} role={self.role}>"
