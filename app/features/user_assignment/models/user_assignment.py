from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    func,
    text,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "user_assignments"


class UserAssignment(Base):
    """One role held by a person, optionally inside a class."""

    __tablename__ = TABLE
    __table_args__ = (
        Index("ix_assigns_person", "person_id"),
        Index("ix_assigns_class", "class_id"),
        Index("ix_assigns_church", "church_id"),
        Index("ix_assigns_role", "role_id"),
        Index(
            "uq_user_assigns_person_role_class",
            "person_id",
            "role_id",
            "church_id",
            text("COALESCE(class_id, 0)"),
            unique=True,
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    person_id = Column(
        Integer,
        ForeignKey("persons.id"),
        nullable=False,
    )
    role_id = Column(
        Integer,
        ForeignKey("roles.id"),
        nullable=False,
    )
    class_id = Column(
        Integer,
        ForeignKey("classes.id"),
        nullable=True,
    )
    is_active = Column(Boolean, nullable=True, default=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    church = relationship("Church")
    person = relationship("Person")
    role = relationship("Role")
    class_ = relationship("SchoolClass")
    attends = relationship("Attend", back_populates="user_assignment")
    subject_follow_ups = relationship(
        "FollowUp",
        foreign_keys="FollowUp.boy_assignment_id",
        back_populates="boy_assignment",
    )
    visitor_follow_ups = relationship(
        "FollowUp",
        foreign_keys="FollowUp.teacher_assignment_id",
        back_populates="teacher_assignment",
    )

    def __repr__(self) -> str:
        return (
            f"<UserAssignment id={self.id} person={self.person_id} "
            f"role={self.role_id} class={self.class_id}>"
        )
