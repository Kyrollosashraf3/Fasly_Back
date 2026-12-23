from datetime import datetime

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.models.enums import SUBSCRIPTION_TYPE_ENUM_NAME, SubscriptionTypeEnum

TABLE = "subscriptions"


class Subscription(Base):
    """Financial transaction (charge / recover) for a participant assignment on a trip."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["boy_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_subscriptions_boy_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["teacher_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_subscriptions_teacher_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["trip_id", "church_id"],
            ["trips.id", "trips.church_id"],
            name="fk_subscriptions_trip_church",
            ondelete="RESTRICT",
        ),
        Index("ix_subscriptions_boy_assignment", "boy_assignment_id"),
        Index("ix_subscriptions_teacher_assignment", "teacher_assignment_id"),
        Index("ix_subscriptions_trip_boy_assignment", "trip_id", "boy_assignment_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    boy_assignment_id = Column(Integer, nullable=False)
    teacher_assignment_id = Column(Integer, nullable=True)
    trip_id = Column(Integer, nullable=False, index=True)
    type = Column(
        Enum(
            SubscriptionTypeEnum,
            name=SUBSCRIPTION_TYPE_ENUM_NAME,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
        index=True,
    )
    value = Column(Integer, nullable=False, default=0)
    # money = جنيه، tokens = طايو من محفظة الولد
    payment_type = Column(
        String(16), nullable=False, default="money", server_default="money", index=True
    )
    note = Column(String, nullable=True)
    date = Column(Date, nullable=True)

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    church = relationship("Church", viewonly=True)
    trip = relationship(
        "Trip",
        back_populates="subscriptions",
        foreign_keys=[trip_id],
        primaryjoin="Subscription.trip_id == Trip.id",
    )
    creator = relationship("User", back_populates="subscriptions")
    boy_assignment = relationship(
        "UserAssignment",
        foreign_keys=[boy_assignment_id],
        primaryjoin="Subscription.boy_assignment_id == UserAssignment.id",
    )
    teacher_assignment = relationship(
        "UserAssignment",
        foreign_keys=[teacher_assignment_id],
        primaryjoin="Subscription.teacher_assignment_id == UserAssignment.id",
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
        if self.teacher_assignment is not None and self.teacher_assignment.person is not None:
            return self.teacher_assignment.person.full_name
        return None

    @property
    def trip_name(self) -> str | None:
        return self.trip.name if self.trip else None

    @property
    def created_by_name(self) -> str | None:
        if self.creator is None:
            return None
        return self.creator.display_name or self.creator.phone

    def __repr__(self) -> str:
        return (
            f"<Subscription id={self.id} boy_assignment_id={self.boy_assignment_id} "
            f"trip_id={self.trip_id} type={self.type} value={self.value}>"
        )
