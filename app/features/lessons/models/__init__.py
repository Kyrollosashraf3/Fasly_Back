"""موديول الفقرات — نماذج الجداول، ملف لكل جدول."""

from app.features.lessons.models.lesson import (
    LESSON_TABLE,
    LESSON_TYPE_DEFAULTS,
    Lesson,
    LessonKind,
)
from app.features.lessons.models.lesson_assign import ASSIGN_TABLE, LessonAssign
from app.features.lessons.models.mission import MISSION_TABLE, Mission

__all__ = [
    "LESSON_TABLE",
    "LESSON_TYPE_DEFAULTS",
    "ASSIGN_TABLE",
    "MISSION_TABLE",
    "LessonKind",
    "Lesson",
    "LessonAssign",
    "Mission",
]
