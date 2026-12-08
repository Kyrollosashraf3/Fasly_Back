"inventory models: item."

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import relationship
from app.db.database import Base
from app.models.enums import InvMovementType, InvRequestStatus

class InventoryItem(Base):
    __tablename__ = "inv_items"
    __table_args__ = (
        CheckConstraint("qty_on_hand >= 0", name="ck_inv_items_qty_nonnegative"),
        CheckConstraint(
            "low_stock_threshold IS NULL OR low_stock_threshold >= 0",
            name="ck_inv_items_threshold_nonnegative",
        ),
        Index("ix_inv_items_church_is_active", "church_id", "is_active"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer, ForeignKey("churches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    category_id = Column(
        Integer, ForeignKey("inv_categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    unit = Column(String(80), nullable=False, default="قطعة", server_default="قطعة")
    is_returnable = Column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    low_stock_threshold = Column(Integer, nullable=True)
    location = Column(Text, nullable=True)
    location_id = Column(
        Integer,
        ForeignKey("inv_locations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    qty_on_hand = Column(Integer, nullable=False, default=0, server_default="0")
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    category = relationship("InventoryCategory", viewonly=True)
    place = relationship("InventoryLocation", viewonly=True)
