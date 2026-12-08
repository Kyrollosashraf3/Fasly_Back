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
        Integer, ForeignKey("persons.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    note = Column(Text, nullable=True)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    item = relationship("InventoryItem", viewonly=True)
    person = relationship("Person", viewonly=True)
    creator = relationship("User", viewonly=True)
    issue_line = relationship("InventoryIssueLine", viewonly=True)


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
        Integer, ForeignKey("inv_items.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    qty_requested = Column(Integer, nullable=False)
    qty_approved = Column(Integer, nullable=True)
    qty_issued = Column(Integer, nullable=False, default=0, server_default="0")
    note = Column(Text, nullable=True)

    request = relationship("InventoryRequest", back_populates="lines")
    item = relationship("InventoryItem", viewonly=True)


class InventoryIssue(Base):
    __tablename__ = "inv_issues"

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer, ForeignKey("churches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    issued_to_person_id = Column(
        Integer, ForeignKey("persons.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    issued_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    issued_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    request_id = Column(
        Integer, ForeignKey("inv_requests.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    expected_return_date = Column(Date, nullable=True)
    note = Column(Text, nullable=True)
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    void_reason = Column(Text, nullable=True)

    recipient = relationship("Person", viewonly=True)
    issuer = relationship("User", foreign_keys=[issued_by], viewonly=True)
    voider = relationship("User", foreign_keys=[voided_by], viewonly=True)
    request = relationship("InventoryRequest", viewonly=True)
    lines = relationship(
        "InventoryIssueLine",
        back_populates="issue",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class InventoryIssueLine(Base):
    __tablename__ = "inv_issue_lines"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_inv_issue_lines_qty"),
        CheckConstraint(
            "qty_returned >= 0 AND qty_lost >= 0 AND qty_returned + qty_lost <= qty",
            name="ck_inv_issue_lines_returned_lost",
        ),
        CheckConstraint(
            "is_returnable OR (qty_returned = 0 AND qty_lost = 0)",
            name="ck_inv_issue_lines_nonreturnable",
        ),
        Index("ix_inv_issue_lines_issue_id", "issue_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    issue_id = Column(
        Integer, ForeignKey("inv_issues.id", ondelete="CASCADE"), nullable=False
    )
    item_id = Column(
        Integer, ForeignKey("inv_items.id", ondelete="RESTRICT"), nullable=False
    )
    request_line_id = Column(
        Integer,
        ForeignKey("inv_request_lines.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    qty = Column(Integer, nullable=False)
    is_returnable = Column(Boolean, nullable=False)
    qty_returned = Column(Integer, nullable=False, default=0, server_default="0")
    qty_lost = Column(Integer, nullable=False, default=0, server_default="0")

    issue = relationship("InventoryIssue", back_populates="lines")
    item = relationship("InventoryItem", viewonly=True)
    request_line = relationship("InventoryRequestLine", viewonly=True)
