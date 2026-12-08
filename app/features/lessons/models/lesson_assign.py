"lessons models: lesson_assign."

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

class LessonAssign(Base):
    """ظهور فقرة في فصل بيوم معين: المدة الفعلية والترتيب والتخطي."""

    __tablename__ = ASSIGN_TABLE
    __table_args__ = (
        UniqueConstraint(
            "lesson_id", "class_id", "date", name="uq_lesson_assign_lesson_class_date"
        ),
        CheckConstraint(
            "minutes IS NULL OR minutes > 0", name="ck_lesson_assign_minutes"
        ),
        Index("ix_lesson_assign_class_date", "class_id", "date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    lesson_id = Column(
        Integer,
        ForeignKey("lesson.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    class_id = Column(
        Integer,
        ForeignKey("school_classes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    date = Column(Date, nullable=False, index=True)
    minutes = Column(Integer, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)
    is_skipped = Column(Boolean, nullable=False, default=False)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    lesson = relationship("Lesson", back_populates="assigns")
    class_ = relationship(
        "SchoolClass", foreign_keys=[class_id], viewonly=True
    )
    missions = relationship(
        "Mission",
        back_populates="assign_",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    creator = relationship("User", foreign_keys=[created_by], viewonly=True)

    def __repr__(self) -> str:
        return (
            f"<LessonAssign id={self.id} lesson={self.lesson_id} "
            f"class={self.class_id} {self.date}>"
        )
