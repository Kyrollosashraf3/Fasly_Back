from datetime import date

from sqlalchemy import Column, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "trips"


class Trip(Base):
    """A church trip whose target classes and participant types live in trip_assigns."""

    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint("id", "church_id", name="uq_trips_id_church"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name = Column(String(200), nullable=False, index=True)
    cost = Column(Integer, nullable=False, default=0)
    created_at = Column(Date, nullable=False, default=date.today, index=True)
    status = Column(String(20), nullable=False, default="active", index=True)
    recorded_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    church = relationship("Church", viewonly=True)
    recorder = relationship("User", back_populates="trips")
    subscriptions = relationship(
        "Subscription",
        back_populates="trip",
        foreign_keys="Subscription.trip_id",
        primaryjoin="Trip.id == Subscription.trip_id",
    )
    trip_attendances = relationship(
        "TripAttendance",
        back_populates="trip",
        foreign_keys="TripAttendance.trip_id",
        primaryjoin="Trip.id == TripAttendance.trip_id",
    )
    assignments = relationship(
        "TripAssignment",
        back_populates="trip",
        foreign_keys="TripAssignment.trip_id",
        primaryjoin="Trip.id == TripAssignment.trip_id",
        cascade="all, delete-orphan",
    )

    @property
    def class_id(self) -> int | None:
        """الفصل الأساسي، للقراءة فقط — الفصول الحقيقية في ``assignments``."""
        ids = self.class_ids
        return ids[0] if ids else None

    @property
    def target_type(self) -> str | None:
        """نوع المستهدف للرحلة (كل تعييناتها من نفس النوع)، للقراءة فقط."""
        types = self.target_types
        return types[0] if len(types) == 1 else None

    @property
    def class_ids(self) -> list[int]:
        return sorted({assignment.class_id for assignment in self.assignments})

    @property
    def target_types(self) -> list[str]:
        return sorted({assignment.target_type for assignment in self.assignments})

    @property
    def targets(self) -> list[dict]:
        return [
            {"class_id": a.class_id, "target_type": a.target_type}
            for a in self.assignments
        ]

    def __repr__(self) -> str:
        return (
            f"<Trip id={self.id} name={self.name!r} "
            f"church_id={self.church_id} date={self.created_at} cost={self.cost}>"
        )
