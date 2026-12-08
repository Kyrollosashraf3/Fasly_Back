"inventory models: category."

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

class InventoryCategory(Base):
    __tablename__ = "inv_categories"
    __table_args__ = (
        UniqueConstraint("church_id", "name", name="uq_inv_categories_church_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer, ForeignKey("churches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
