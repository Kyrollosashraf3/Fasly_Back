"lessons models: lesson."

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

class LessonKind(str, Enum):
    """نوع الفقرة: ثابتة أسبوعية، متحركة في المكتبة، أو مرة واحدة لفصل."""

    CONSTANT = "constant"
    DYNAMIC = "dynamic"
    ONCE = "once"

class Lesson(Base):
    """الفقرة نفسها (المحتوى) داخل كنيسة واحدة."""

    __tablename__ = LESSON_TABLE
    __table_args__ = (
        CheckConstraint(
            "kind IN ('constant', 'dynamic', 'once')", name="ck_lesson_kind"
        ),
        CheckConstraint(
            "(kind = 'constant' AND weekday BETWEEN 1 AND 7)"
            " OR (kind <> 'constant' AND weekday IS NULL)",
            name="ck_lesson_kind_weekday",
        ),
        CheckConstraint("minutes IS NULL OR minutes > 0", name="ck_lesson_minutes"),
        Index("ix_lesson_church_kind_active", "church_id", "kind", "is_active"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    kind = Column(String(20), nullable=False)
    type = Column(Text, nullable=False)
    address = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    reference = Column(Text, nullable=True)
    minutes = Column(Integer, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)
    weekday = Column(SmallInteger, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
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

    assigns = relationship(
        "LessonAssign",
        back_populates="lesson",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    creator = relationship("User", foreign_keys=[created_by], viewonly=True)

    def __repr__(self) -> str:
        return (
            f"<Lesson id={self.id} church={self.church_id} kind={self.kind} "
            f"type={self.type!r}>"
        )
