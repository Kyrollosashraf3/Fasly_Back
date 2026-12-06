from datetime import date

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.models.enums import FOLLOW_ENUM_NAME, FollowEnum

TABLE = "follow_ups"


class FollowUp(Base):
    """One follow-up contact, for a boy or for a servant, using assignments."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["boy_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_follow_ups_boy_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["teacher_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_follow_ups_teacher_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_follow_ups_class_church",
            ondelete="RESTRICT",
        ),
        Index("ix_follow_ups_class_id_action_date", "class_id", "action_date"),
        Index(
            "ix_follow_ups_boy_assignment_id_action_date",
            "boy_assignment_id",
            "action_date",
        ),
        Index(
            "ix_follow_ups_teacher_assignment_id_action_date",
            "teacher_assignment_id",
            "action_date",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    teacher_assignment_id = Column(Integer, nullable=False, index=True)
    boy_assignment_id = Column(Integer, nullable=False, index=True)
    class_id = Column(Integer, nullable=True, index=True)
    action_date = Column(Date, nullable=False, default=date.today, index=True)
    status = Column(
        Enum(
            FollowEnum,
            name=FOLLOW_ENUM_NAME,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
    )
    note = Column(Text, nullable=True)
    recorded_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    church = relationship("Church", viewonly=True)
    
    teacher_assignment = relationship(
        "UserAssignment",
        foreign_keys=[teacher_assignment_id],
        primaryjoin="FollowUp.teacher_assignment_id == UserAssignment.id",
        back_populates="visitor_follow_ups",
    )
    boy_assignment = relationship(
        "UserAssignment",
        foreign_keys=[boy_assignment_id],
        primaryjoin="FollowUp.boy_assignment_id == UserAssignment.id",
        back_populates="subject_follow_ups",
    )
    
    class_ = relationship(
        "SchoolClass",
        back_populates="follow_ups",
        foreign_keys=[class_id],
        primaryjoin="FollowUp.class_id == SchoolClass.id",
    )
    recorder = relationship("User", back_populates="follow_ups")

    @property
    def person_id(self) -> int | None:
        return self.boy_assignment.person_id if self.boy_assignment else None

    @property
    def boy_name(self) -> str | None:
        person = self.boy_assignment.person if self.boy_assignment else None
        return person.full_name if person else None

    @property
    def teacher_name(self) -> str | None:
        person = self.teacher_assignment.person if self.teacher_assignment else None
        return person.full_name if person else None

    def __repr__(self) -> str:
        return (
            f"<FollowUp id={self.id} "
            f"teacher_assignment_id={self.teacher_assignment_id} "
            f"boy_assignment_id={self.boy_assignment_id} "
            f"class_id={self.class_id} date={self.action_date} "
            f"status={self.status}>"
        )
