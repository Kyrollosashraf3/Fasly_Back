"""Class and participant type targeted by a trip."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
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
        ForeignKeyConstraint(
            ["trip_id", "church_id"],
            ["trips.id", "trips.church_id"],
            name="fk_trip_assigns_trip_church",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_trip_assigns_class_church",
            ondelete="RESTRICT",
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
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    trip_id = Column(Integer, nullable=False, index=True)
    class_id = Column(Integer, nullable=False)
    target_type = Column(String(20), nullable=False)

    church = relationship("Church", viewonly=True)
    trip = relationship(
        "Trip",
        back_populates="assignments",
        foreign_keys=[trip_id],
        primaryjoin="TripAssignment.trip_id == Trip.id",
    )
    class_ = relationship(
        "SchoolClass",
        back_populates="trip_assignments",
        foreign_keys=[class_id],
        primaryjoin="TripAssignment.class_id == SchoolClass.id",
    )
