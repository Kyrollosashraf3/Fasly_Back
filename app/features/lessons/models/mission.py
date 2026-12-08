"lessons models: mission."

from __future__ import annotations
from enum import Enum
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship
from app.db.database import Base

LESSON_TABLE = "lesson"
ASSIGN_TABLE = "lesson_assign"
MISSION_TABLE = "mission"
LESSON_TYPE_DEFAULTS = (
    "كتاب مقدس",
    "عقيدة",
    "طقس",
    "ألعاب",
    "عمل فني",
    "فيديو",
    "سلوك"
)

class Mission(Base):
    """خادم مسؤول عن فقرة واحدة في فصل واحد (التعيين هو ``user_assigns.id``)."""

    __tablename__ = MISSION_TABLE
    __table_args__ = (
        UniqueConstraint(
            "lesson_assign_id",
            "teacher_user_assign_id",
            name="uq_mission_assign_teacher",
        ),
        Index("ix_mission_teacher", "teacher_user_assign_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    lesson_assign_id = Column(
        Integer,
        ForeignKey("lesson_assign.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    teacher_user_assign_id = Column(
        Integer,
        ForeignKey("user_assigns.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    assign_ = relationship("LessonAssign", back_populates="missions")
    teacher = relationship(
        "UserAssignment", foreign_keys=[teacher_user_assign_id], viewonly=True
    )
    creator = relationship("User", foreign_keys=[created_by], viewonly=True)

    def __repr__(self) -> str:
        return (
            f"<Mission id={self.id} assign={self.lesson_assign_id} "
            f"teacher={self.teacher_user_assign_id}>"
        )
