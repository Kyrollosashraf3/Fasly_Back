"""inventory models: location (أماكن تخزين وسائل الإيضاح)."""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from app.db.database import Base


class InventoryLocation(Base):
    """مكان تخزين داخل المخزن (رف / دولاب / مخزن فرعي).

    الأصناف والحركات بتشير ليه بـ ``location_id`` بدل النص الحر، فبقى ممكن
    نعرف كل حاجة متخزنة فين أثناء استلام بضاعة جديدة.
    """

    __tablename__ = "inv_locations"
    __table_args__ = (
        UniqueConstraint("church_id", "name", name="uq_inv_locations_church_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer, ForeignKey("churches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name = Column(Text, nullable=False)
    note = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
