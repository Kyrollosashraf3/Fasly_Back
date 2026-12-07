from sqlalchemy import ForeignKeyConstraint, Column, DateTime, ForeignKey, Integer, UniqueConstraint, func
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "general_admin_classes"


class GeneralAdminClass(Base):
    """Which classes a stage amin assignment is responsible for.

    Keyed by the ``GENERAL_ADMIN`` assignment, so the scope belongs to the
    person/role/class assignment rather than to a legacy servant row. One row
    per (assignment, class).
    """

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["teacher_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_general_admin_classes_assignment_church",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "teacher_assignment_id",
            "class_id",
            name="uq_general_admin_classes_assignment_class",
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
    class_id = Column(
        Integer,
        ForeignKey("school_classes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Relationships
    church = relationship("Church", viewonly=True)
    teacher_assignment = relationship(
        "UserAssignment",
        foreign_keys=[teacher_assignment_id],
        primaryjoin="GeneralAdminClass.teacher_assignment_id == UserAssignment.id",
    )
    class_ = relationship("SchoolClass")

    def __repr__(self) -> str:
        return (
            f"<GeneralAdminClass id={self.id} "
            f"teacher_assignment_id={self.teacher_assignment_id} class_id={self.class_id}>"
        )

