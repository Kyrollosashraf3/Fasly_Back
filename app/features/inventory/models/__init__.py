"""موديول وسائل الإيضاح — نماذج الجداول، ملف لكل جدول."""

from app.features.inventory.models.category import InventoryCategory
from app.features.inventory.models.issue import InventoryIssue, InventoryIssueLine
from app.features.inventory.models.item import InventoryItem
from app.features.inventory.models.location import InventoryLocation
from app.features.inventory.models.movement import InventoryMovement
from app.features.inventory.models.request import InventoryRequest, InventoryRequestLine

__all__ = [
    "InventoryCategory",
    "InventoryLocation",
    "InventoryItem",
    "InventoryMovement",
    "InventoryRequest",
    "InventoryRequestLine",
    "InventoryIssue",
    "InventoryIssueLine",
]
