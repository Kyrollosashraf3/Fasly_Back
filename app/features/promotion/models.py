"""Service years and annual promotion audit batches.

A service year (السنة الخدمية) is one academic/service cycle inside a church.
Every assignment can carry the year it belongs to, so closing a year and
opening a new one never overwrites the old records.
"""

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

SERVICE_YEAR_TABLE = "service_years"
PROMOTION_BATCH_TABLE = "promotion_batches"


class ServiceYear(Base):
    __tablename__ = SERVICE_YEAR_TABLE
    __table_args__ = (
        UniqueConstraint("church_id", "name", name="uq_service_years_church_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name = Column(String(100), nullable=False)
    starts_on = Column(Date, nullable=False, default=date.today)
    ends_on = Column(Date, nullable=False, default=date.today)
    is_current = Column(Boolean, nullable=False, default=False)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    church = relationship("Church", viewonly=True)


class PromotionBatch(Base):
    """Audit row of one promotion / year-close action (who, when, how many)."""

    __tablename__ = PROMOTION_BATCH_TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["church_id"], ["churches.id"], name="fk_promotion_batches_church",
            ondelete="RESTRICT",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(Integer, nullable=False, index=True)
    kind = Column(String(20), nullable=False, default="boys")  # boys | servants
    action = Column(String(30), nullable=False, default="promote")
    from_year_id = Column(
        Integer, ForeignKey("service_years.id", ondelete="SET NULL"), nullable=True
    )
    to_year_id = Column(
        Integer, ForeignKey("service_years.id", ondelete="SET NULL"), nullable=True
    )
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    total_rows = Column(Integer, nullable=False, default=0)
    closed_count = Column(Integer, nullable=False, default=0)
    created_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    details = Column(JSON, nullable=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
