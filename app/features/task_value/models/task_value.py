from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "task_values"


class TaskValue(Base):
    """Recitation record for one boy assignment on one task."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["boy_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_task_values_boy_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_task_values_class_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["task_id", "church_id"],
            ["tasks.id", "tasks.church_id"],
            name="fk_task_values_task_church",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "task_id",
            "boy_assignment_id",
            name="uq_task_values_task_id_boy_assignment_id",
        ),
        Index("ix_task_values_task_id_received", "task_id", "received"),
        Index("ix_task_values_boy_assignment", "boy_assignment_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    class_id = Column(Integer, nullable=False, index=True)
    task_id = Column(Integer, nullable=False, index=True)
    boy_assignment_id = Column(Integer, nullable=False)
    action_date = Column(Date, nullable=False, index=True)
    received = Column(Boolean, nullable=False, default=False, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    church = relationship("Church", viewonly=True)
    class_ = relationship(
        "SchoolClass",
        back_populates="task_values",
        foreign_keys=[class_id],
        primaryjoin="TaskValue.class_id == SchoolClass.id",
    )
    task = relationship(
        "Task",
        back_populates="task_values",
        foreign_keys=[task_id],
        primaryjoin="TaskValue.task_id == Task.id",
    )
    boy_assignment = relationship(
        "UserAssignment",
        foreign_keys=[boy_assignment_id],
        primaryjoin="TaskValue.boy_assignment_id == UserAssignment.id",
    )
    creator = relationship("User", back_populates="task_values")

    @property
    def person_id(self) -> int | None:
        return self.boy_assignment.person_id if self.boy_assignment else None

    @property
    def boy_name(self) -> str | None:
        person = self.boy_assignment.person if self.boy_assignment else None
        return person.full_name if person else None

    @property
    def task_name(self) -> str | None:
        return self.task.task_name if self.task else None

    @property
    def task_value(self) -> int:
        return self.task.value if self.task is not None else 0

    @property
    def created_by_name(self) -> str | None:
        if self.creator is None:
            return None
        return self.creator.display_name or self.creator.phone

    def __repr__(self) -> str:
        return (
            f"<TaskValue id={self.id} task_id={self.task_id} "
            f"boy_assignment_id={self.boy_assignment_id} received={self.received}>"
        )
