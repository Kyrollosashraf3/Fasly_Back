"""Class and participant role targeted by a trip."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.database import Base


class TripAssignment(Base):
    __tablename__ = "trip_assigns"
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('boy', 'teacher')",
            name="ck_trip_assigns_target_type",
        ),
        UniqueConstraint(
            "trip_id",
            "class_id",
            "target_type",
            name="uq_trip_assigns_trip_class_target",
        ),
        Index("ix_trip_assigns_class", "class_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    trip_id = Column(
        Integer,
        ForeignKey("trips.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    class_id = Column(
        Integer,
        ForeignKey("classes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    target_type = Column(String(20), nullable=False)

    trip = relationship("Trip", back_populates="assignments")
    class_ = relationship("SchoolClass")
