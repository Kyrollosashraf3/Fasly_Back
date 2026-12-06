"""Trip attendance sheet - one row per (trip, participant assignment)."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "trip_attendances"


class TripAttendance(Base):
    """Trip attendance & group leader assignment for one participant on a trip."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["boy_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_trip_attendances_boy_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["teacher_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_trip_attendances_teacher_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["trip_id", "church_id"],
            ["trips.id", "trips.church_id"],
            name="fk_trip_attendances_trip_church",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "trip_id",
            "boy_assignment_id",
            name="uq_trip_attendances_trip_id_boy_assignment_id",
        ),
        Index("ix_trip_attendances_boy_assignment", "boy_assignment_id"),
        Index("ix_trip_attendances_teacher_assignment", "teacher_assignment_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    trip_id = Column(Integer, nullable=False, index=True)
    boy_assignment_id = Column(Integer, nullable=False)
    teacher_assignment_id = Column(Integer, nullable=True)
    attend_flag = Column(Boolean, nullable=False, default=False, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    church = relationship("Church", viewonly=True)
    trip = relationship(
        "Trip",
        back_populates="trip_attendances",
        foreign_keys=[trip_id],
        primaryjoin="TripAttendance.trip_id == Trip.id",
    )
    boy_assignment = relationship(
        "UserAssignment",
        foreign_keys=[boy_assignment_id],
        primaryjoin="TripAttendance.boy_assignment_id == UserAssignment.id",
    )
    teacher_assignment = relationship(
        "UserAssignment",
        foreign_keys=[teacher_assignment_id],
        primaryjoin="TripAttendance.teacher_assignment_id == UserAssignment.id",
    )

    @property
    def participant_name(self) -> str | None:
        if self.boy_assignment is not None and self.boy_assignment.person is not None:
            return self.boy_assignment.person.full_name
        return None

    @property
    def boy_name(self) -> str | None:
        return self.participant_name

    @property
    def teacher_name(self) -> str | None:
        if (
            self.teacher_assignment is not None
            and self.teacher_assignment.person is not None
        ):
            return self.teacher_assignment.person.full_name
        return None

    @property
    def trip_name(self) -> str | None:
        return self.trip.name if self.trip else None

    def __repr__(self) -> str:
        return (
            f"<TripAttendance id={self.id} trip_id={self.trip_id} "
            f"boy_assignment_id={self.boy_assignment_id} "
            f"teacher_assignment_id={self.teacher_assignment_id} "
            f"attend_flag={self.attend_flag}>"
        )
