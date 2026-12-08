"""النظام الفصلي: مكتبة الفقرات، توزيعها على الفصول، والخدام المسؤولين عنها.

الفقرة (``lesson``) محتوى عام في الكنيسة، وتوزيعها (``lesson_assign``) هو
ظهورها في فصل بيوم ومدة وترتيب، والمهمة (``mission``) تربط خادمًا بتوزيع واحد.
الكنيسة تُقرأ من ``lesson.church_id``؛ التوزيع والمهمة بيتبعوا الفقرة والفصل،
فمالهمش ``church_id`` مستقل.
"""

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

#: الأنواع المقترحة في الـ form؛ الفقرة نفسها تقبل أي ``type`` نصي.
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
