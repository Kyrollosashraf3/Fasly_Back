from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "school_classes"


class SchoolClass(Base):
    """A class group for one academic year inside a church."""

    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint("id", "church_id", name="uq_classes_id_church"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name = Column(String(100), nullable=False, index=True)
    academic_year = Column(String(20), nullable=False, index=True)
    sort_order = Column(Integer, nullable=True, index=True)
    next_class_id = Column(
        Integer,
        ForeignKey("school_classes.id", ondelete="SET NULL", name="fk_classes_next_class"),
        nullable=True,
    )
    is_terminal = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    church = relationship("Church", viewonly=True)
    user_assignments = relationship(
        "UserAssignment",
        back_populates="class_",
        foreign_keys="UserAssignment.class_id",
        primaryjoin="SchoolClass.id == UserAssignment.class_id",
    )
    attends = relationship("Attend", back_populates="class_")
    follow_ups = relationship("FollowUp", back_populates="class_")
    teacher_checks = relationship("TeacherCheck", back_populates="class_")
    tasks = relationship("Task", back_populates="class_")
    task_values = relationship("TaskValue", back_populates="class_")
    teams = relationship("Team", back_populates="class_")
    trip_assignments = relationship(
        "TripAssignment",
        back_populates="class_",
        foreign_keys="TripAssignment.class_id",
        primaryjoin="SchoolClass.id == TripAssignment.class_id",
    )

    def __repr__(self) -> str:
        return (
            f"<SchoolClass id={self.id} name={self.name!r} "
            f"year={self.academic_year}>"
        )
