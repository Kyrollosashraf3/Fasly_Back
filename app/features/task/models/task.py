from datetime import date

from sqlalchemy import Column, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "tasks"


class Task(Base):
    """Competition / task inside a class with its reward value."""

    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint("id", "church_id", name="uq_tasks_id_church"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    task_name = Column(String(200), nullable=False, index=True)
    value = Column(Integer, nullable=False, default=0)
    class_id = Column(
        Integer,
        ForeignKey("school_classes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )


    created_at = Column(Date, nullable=False, default=date.today, index=True)
    status = Column(String(20), nullable=False, default="active", index=True)

    church = relationship("Church", viewonly=True)
    class_ = relationship("SchoolClass", back_populates="tasks")
    task_values = relationship(
        "TaskValue",
        back_populates="task",
        foreign_keys="TaskValue.task_id",
        primaryjoin="Task.id == TaskValue.task_id",
    )

    def __repr__(self) -> str:
        return (
            f"<Task id={self.id} name={self.task_name!r} "
            f"class_id={self.class_id} value={self.value}>"
        )
