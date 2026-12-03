from datetime import date

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "trips"


class Trip(Base):
    """رحلة واحدة يسجل فيها فصل اشتراكات الأولاد.

    ``class_id`` يلمح الفصل الذي تتبع له الرحلة في لحظة التسجيل ولا يتغير
    عند نقل الصفوف بين الفصول لاحقًا. ``cost`` قيمة الاشتراك بالجنيه لكل
    ولد و ``created_at`` التاريخ الذي سجل فيه الخادم الرحلة.
    """

    __tablename__ = TABLE
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('boy', 'teacher')",
            name="ck_trips_target_type",
        ),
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
    class_id = Column(
        Integer,
        ForeignKey("classes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    created_at = Column(Date, nullable=False, default=date.today, index=True)
    status = Column(String(20), nullable=False, default='active', index=True)
    target_type = Column(String(20), nullable=True)
    recorded_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Relationships
    church = relationship("Church")
    class_ = relationship("SchoolClass", back_populates="trips")
    recorder = relationship("User", back_populates="trips")
    subscriptions = relationship("Subscription", back_populates="trip")
    trip_attendances = relationship("TripAttendance", back_populates="trip")
    assignments = relationship(
        "TripAssignment", back_populates="trip", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return (
            f"<Trip id={self.id} name={self.name!r} "
            f"class_id={self.class_id} date={self.created_at} cost={self.cost}>"
        )

    @property
    def class_ids(self) -> list[int]:
        return sorted({assignment.class_id for assignment in self.assignments})