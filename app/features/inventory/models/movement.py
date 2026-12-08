"inventory models: movement."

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

class InventoryMovement(Base):
    __tablename__ = "inv_movements"
    __table_args__ = (
        CheckConstraint("qty <> 0", name="ck_inv_movements_qty_nonzero"),
        CheckConstraint(
            "(type IN ('in', 'return') AND qty > 0) OR "
            "(type IN ('out', 'write_off') AND qty < 0) OR "
            "(type = 'adjust')",
            name="ck_inv_movements_type_sign",
        ),
        Index("ix_inv_movements_item_created", "item_id", text("created_at DESC")),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer, ForeignKey("churches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    item_id = Column(
        Integer, ForeignKey("inv_items.id", ondelete="RESTRICT"), nullable=False
    )
    type = Column(
        Enum(
            InvMovementType,
            name="inv_movement_type",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
    )
    qty = Column(Integer, nullable=False)
    issue_line_id = Column(
        Integer, ForeignKey("inv_issue_lines.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    person_id = Column(
        Integer,
        ForeignKey("persons.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    location_id = Column(
        Integer,
        ForeignKey("inv_locations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    note = Column(Text, nullable=True)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    item = relationship("InventoryItem", viewonly=True)
    place = relationship("InventoryLocation", viewonly=True)
    person = relationship("Person", viewonly=True)
    creator = relationship("User", viewonly=True)
    issue_line = relationship("InventoryIssueLine", viewonly=True)
