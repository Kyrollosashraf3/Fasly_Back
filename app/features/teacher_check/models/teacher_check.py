from datetime import date

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "teacher_checks"


class TeacherCheck(Base):
    """Weekly review of a servant assignment inside a class."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["teacher_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_teacher_checks_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_teacher_checks_class_church",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "teacher_assignment_id",
            "date",
            name="uq_teacher_checks_teacher_assignment_date",
        ),
        Index("ix_teacher_checks_class_id_date", "class_id", "date"),
        Index("ix_teacher_checks_assignment", "teacher_assignment_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    teacher_assignment_id = Column(Integer, nullable=False)
    class_id = Column(Integer, nullable=False, index=True)
    date = Column(Date, nullable=False, default=date.today, index=True)

    # TRUE or NULL only - a fact that did not happen is not stored as "false",
    # and a servant who did nothing that Friday keeps no row at all.
    attend = Column(Boolean, nullable=True, default=None)
    prepare = Column(Boolean, nullable=True, default=None)
    liturgy = Column(Boolean, nullable=True, default=None)
    follow = Column(Boolean, nullable=True, default=None)
    teachers_meeting = Column(Boolean, nullable=True, default=None)
    note = Column(Text, nullable=True)

    recorded_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    church = relationship("Church", viewonly=True)
    teacher_assignment = relationship(
        "UserAssignment",
        foreign_keys=[teacher_assignment_id],
        primaryjoin="TeacherCheck.teacher_assignment_id == UserAssignment.id",
        back_populates="teacher_checks",
    )
    class_ = relationship(
        "SchoolClass",
        back_populates="teacher_checks",
        foreign_keys=[class_id],
        primaryjoin="TeacherCheck.class_id == SchoolClass.id",
    )
    recorder = relationship("User", back_populates="teacher_checks")

    @property
    def teacher_id(self) -> int:
        """Legacy alias: the wire calls the servant assignment ``teacher_id``."""
        return self.teacher_assignment_id

    @property
    def teacher_name(self) -> str | None:
        if self.teacher_assignment is not None and self.teacher_assignment.person is not None:
            return self.teacher_assignment.person.full_name
        return None

    def __repr__(self) -> str:
        return (
            f"<TeacherCheck id={self.id} teacher_assignment_id={self.teacher_assignment_id} "
            f"class_id={self.class_id} date={self.date} attend={self.attend}>"
        )
