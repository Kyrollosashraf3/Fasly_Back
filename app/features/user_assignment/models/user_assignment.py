from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

# Register the ServiceYear mapper before UserAssignment resolves its relationship.
from app.features.promotion.models import ServiceYear  # noqa: F401

TABLE = "user_assigns"


class UserAssignment(Base):
    """Central membership linking a person, role, church, and optional class."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["person_id", "church_id"],
            ["persons.id", "persons.church_id"],
            name="fk_user_assigns_person_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_user_assigns_class_church",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "church_id", name="uq_user_assigns_id_church"),
        Index("ix_assigns_person", "person_id"),
        Index("ix_assigns_class", "class_id"),
        Index("ix_assigns_church", "church_id"),
        Index("ix_assigns_role", "role_id"),
        # History keeps old inactive rows; only the active rows are unique.
        Index(
            "uq_user_assigns_active_person_role_class_year",
            "person_id",
            "role_id",
            "church_id",
            text("COALESCE(class_id, 0)"),
            text("COALESCE(service_year_id, 0)"),
            unique=True,
            postgresql_where=text("is_active"),
            sqlite_where=text("is_active"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    person_id = Column(Integer, nullable=False)
    role_id = Column(
        Integer,
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    class_id = Column(Integer, nullable=True)
    service_year_id = Column(
        Integer,
        ForeignKey("service_years.id", ondelete="SET NULL", name="fk_assigns_service_year"),
        nullable=True,
        index=True,
    )
    ended_at = Column(Date, nullable=True)
    end_reason = Column(String(32), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    church = relationship("Church", viewonly=True)
    service_year = relationship("ServiceYear", viewonly=True)
    person = relationship(
        "Person",
        back_populates="assignments",
        foreign_keys=[person_id],
        primaryjoin="UserAssignment.person_id == Person.id",
    )
    role = relationship("Role")
    class_ = relationship(
        "SchoolClass",
        back_populates="user_assignments",
        foreign_keys=[class_id],
        primaryjoin="UserAssignment.class_id == SchoolClass.id",
    )

    attends = relationship("Attend", overlaps="attends,church", back_populates="user_assignment")
    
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
    teacher_checks = relationship(
        "TeacherCheck",
        foreign_keys="TeacherCheck.teacher_assignment_id",
        back_populates="teacher_assignment",
    )
    team_assignments = relationship(
        "TeamAssignment",
        foreign_keys="TeamAssignment.assignment_id",
        back_populates="assignment",
    )

    def __repr__(self) -> str:
        return (
            f"<UserAssignment id={self.id} person={self.person_id} "
            f"role={self.role_id} church={self.church_id} class={self.class_id} "
            f"active={self.is_active}>"
        )

