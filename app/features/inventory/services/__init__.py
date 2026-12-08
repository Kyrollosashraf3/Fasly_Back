"""inventory services — composed from one mixin per entity."""

from app.core.data.base import BaseService

from .base import InventoryBaseMixin

from .category import InventoryCategoryMixin

from .location import InventoryLocationMixin

from .item import InventoryItemMixin

from .stock import InventoryStockMixin

from .request import InventoryRequestMixin

from .issue import InventoryIssueMixin

from .report import InventoryReportMixin

from ._shared import *  # noqa: F401,F403

class InventoryService(InventoryBaseMixin, InventoryCategoryMixin, InventoryLocationMixin, InventoryItemMixin, InventoryStockMixin, InventoryRequestMixin, InventoryIssueMixin, InventoryReportMixin, BaseService):

    """The HTTP-facing service used by all inventory routes."""
