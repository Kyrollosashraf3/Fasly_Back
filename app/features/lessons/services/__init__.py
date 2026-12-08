"""lessons services — composed from one mixin per entity."""

from app.core.data.base import BaseService

from .base import LessonBaseMixin

from .library import LessonLibraryMixin

from .assignments import LessonAssignmentsMixin

from .plan import LessonPlanMixin

from .missions import LessonMissionsMixin

from .excel import LessonExcelMixin

from ._shared import *  # noqa: F401,F403

class LessonService(LessonBaseMixin, LessonLibraryMixin, LessonAssignmentsMixin, LessonPlanMixin, LessonMissionsMixin, LessonExcelMixin, BaseService):

    """The HTTP-facing service used by all lessons routes."""
