"""موديول وسائل الإيضاح — عقود الـ API، ملف لكل كيان."""

from app.features.inventory.schemas.category import (
    InventoryCategoryCreate,
    InventoryCategoryOut,
    InventoryCategoryUpdate,
)
from app.features.inventory.schemas.issue import (
    InventoryIssueCreate,
    InventoryIssueLineCreate,
    InventoryIssueLineOut,
    InventoryIssueOut,
    InventoryIssueReturn,
    InventoryIssueVoid,
    InventoryReturnLine,
)
from app.features.inventory.schemas.item import (
    InventoryItemCreate,
    InventoryItemOut,
    InventoryItemUpdate,
)
from app.features.inventory.schemas.report import InventoryOutstandingOut, InventorySummary
from app.features.inventory.schemas.request import (
    InventoryRequestApprove,
    InventoryRequestApproveLine,
    InventoryRequestCreate,
    InventoryRequestLineCreate,
    InventoryRequestLineOut,
    InventoryRequestOut,
    InventoryRequestReject,
)
from app.features.inventory.schemas.stock import (
    InventoryAdjust,
    InventoryMovementOut,
    InventoryStockIn,
    InventoryStockLine,
    InventoryWriteOff,
)

__all__ = [
    "InventoryCategoryCreate",
    "InventoryCategoryUpdate",
    "InventoryCategoryOut",
    "InventoryItemCreate",
    "InventoryItemUpdate",
    "InventoryItemOut",
    "InventoryStockLine",
    "InventoryStockIn",
    "InventoryAdjust",
    "InventoryWriteOff",
    "InventoryMovementOut",
    "InventoryRequestLineCreate",
    "InventoryRequestCreate",
    "InventoryRequestApproveLine",
    "InventoryRequestApprove",
    "InventoryRequestReject",
    "InventoryRequestLineOut",
    "InventoryRequestOut",
    "InventoryIssueLineCreate",
    "InventoryIssueCreate",
    "InventoryReturnLine",
    "InventoryIssueReturn",
    "InventoryIssueVoid",
    "InventoryIssueLineOut",
    "InventoryIssueOut",
    "InventoryOutstandingOut",
    "InventorySummary",
]
