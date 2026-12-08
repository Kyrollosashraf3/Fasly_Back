"inventory models: issue."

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
