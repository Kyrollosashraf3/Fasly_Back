from datetime import date

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.models.enums import FOLLOW_ENUM_NAME, FollowEnum

TABLE = "follow_ups"


class FollowUp(Base):
    """Weekly follow-up contact logged by a servant for one boy.

    Both people are referenced through their :class:`UserAssignment` row: the
    boy's ``BOY`` assignment and the servant's ``TEACHER`` assignment. The
    assignment carries the person, role and class, so the row no longer keeps
    ``boy_id`` / ``teacher_id``.

    ``class_id`` is a *historical snapshot* taken on ``action_date`` - it is
    never updated when boys are promoted.

    Every FK here is RESTRICT: history is never cascade-deleted, and an
    assignment, class or account that has recorded follow-ups cannot be
    deleted by accident.
    """

    __tablename__ = TABLE
    __table_args__ = (
        Index("ix_follow_ups_class_id_action_date", "class_id", "action_date"),
        Index(
            "ix_follow_ups_boy_assignment_id_action_date",
            "boy_assignment_id",
            "action_date",
        ),
        Index(
            "ix_follow_ups_teacher_assignment_id_action_date",
            "teacher_assignment_id",
            "action_date",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    teacher_assignment_id = Column(
        Integer,
        ForeignKey(
            "user_assignments.id",
            name="fk_follow_ups_teacher_assignment",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    boy_assignment_id = Column(
        Integer,
        ForeignKey(
            "user_assignments.id",
            name="fk_follow_ups_boy_assignment",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    class_id = Column(
        Integer,
        ForeignKey("classes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action_date = Column(Date, nullable=False, default=date.today, index=True)
    status = Column(
        Enum(
            FollowEnum,
            name=FOLLOW_ENUM_NAME,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
    )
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

    # Relationships
    church = relationship("Church")
    teacher_assignment = relationship(
        "UserAssignment",
        foreign_keys=[teacher_assignment_id],
        back_populates="teacher_follow_ups",
    )
    boy_assignment = relationship(
        "UserAssignment",
        foreign_keys=[boy_assignment_id],
        back_populates="boy_follow_ups",
    )
    class_ = relationship("SchoolClass", back_populates="follow_ups")
    recorder = relationship("User", back_populates="follow_ups")

    def __repr__(self) -> str:
        return (
            f"<FollowUp id={self.id} "
            f"teacher_assignment_id={self.teacher_assignment_id} "
            f"boy_assignment_id={self.boy_assignment_id} "
            f"class_id={self.class_id} date={self.action_date} "
            f"status={self.status}>"
        )
