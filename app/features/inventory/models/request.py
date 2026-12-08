"inventory models: request."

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

class InventoryRequest(Base):
    __tablename__ = "inv_requests"
    __table_args__ = (Index("ix_inv_requests_church_status", "church_id", "status"),)

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer, ForeignKey("churches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    requested_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    class_id = Column(
        Integer, ForeignKey("school_classes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    needed_date = Column(Date, nullable=True)
    purpose = Column(Text, nullable=True)
    status = Column(
        Enum(
            InvRequestStatus,
            name="inv_request_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
        default=InvRequestStatus.PENDING,
        server_default=InvRequestStatus.PENDING.value,
    )
    reject_reason = Column(Text, nullable=True)
    requested_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decided_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    requester = relationship("User", foreign_keys=[requested_by], viewonly=True)
    decider = relationship("User", foreign_keys=[decided_by], viewonly=True)
    class_ = relationship("SchoolClass", viewonly=True)
    lines = relationship(
        "InventoryRequestLine",
        back_populates="request",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

class InventoryRequestLine(Base):
    __tablename__ = "inv_request_lines"
    __table_args__ = (
        UniqueConstraint("request_id", "item_id", name="uq_inv_request_lines_request_item"),
        CheckConstraint("qty_requested > 0", name="ck_inv_request_lines_qty_requested"),
        CheckConstraint(
            "qty_approved IS NULL OR qty_approved >= 0",
            name="ck_inv_request_lines_qty_approved",
        ),
        CheckConstraint("qty_issued >= 0", name="ck_inv_request_lines_qty_issued"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(
        Integer, ForeignKey("inv_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id = Column(
        Integer,
        ForeignKey("inv_items.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    #: سطر «صنف مش موجود في المخزن»: الطالب كتب الاسم بنفسه. لما الطلب يتقبل
    #: بيتعمل له صنف جديد ويتربط بالسطر (``item_id`` يتلي).
    requested_name = Column(Text, nullable=True)
    requested_unit = Column(String(80), nullable=True)
    requested_category_id = Column(
        Integer,
        ForeignKey("inv_categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    qty_requested = Column(Integer, nullable=False)
    qty_approved = Column(Integer, nullable=True)
    qty_issued = Column(Integer, nullable=False, default=0, server_default="0")
    note = Column(Text, nullable=True)

    request = relationship("InventoryRequest", back_populates="lines")
    item = relationship("InventoryItem", viewonly=True)
    requested_category = relationship("InventoryCategory", viewonly=True)
