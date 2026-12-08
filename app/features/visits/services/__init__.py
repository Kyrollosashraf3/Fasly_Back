"""visits services — composed from one mixin per entity."""

from app.core.data.base import BaseService

from .base import VisitBaseMixin

from .father import VisitFatherMixin

from .slot import VisitSlotMixin

from .request import VisitRequestMixin

from .visit import VisitMixin

from ._shared import *  # noqa: F401,F403

class VisitService(VisitBaseMixin, VisitFatherMixin, VisitSlotMixin, VisitRequestMixin, VisitMixin, BaseService):

    """The HTTP-facing service used by all visits routes."""
