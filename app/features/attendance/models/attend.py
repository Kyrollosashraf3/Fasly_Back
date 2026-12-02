from datetime import date

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "attends"


class Attend(Base):
    """Friday attendance of one person, recorded through a user assignment.

    ``present=True`` = حاضر, ``False`` = غائب. The assignment says *who* the
    row is for (``person_id``) and which role/class that person holds.

    ``class_id`` is a *historical snapshot* of the assignment's class on
    ``date``; moving a person to another class never rewrites old rows.

    Every FK here is RESTRICT: this row outlives the assignment, the class and
    the account that recorded it.
    """

    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint(
            "user_assignment_id",
            "date",
            name="uq_attends_user_assignment_date",
        ),
        Index("ix_attends_class_id_date", "class_id", "date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    user_assignment_id = Column(
        Integer,
        ForeignKey(
            "user_assignments.id",
            name="fk_attends_user_assignment",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    class_id = Column(
        Integer,
        ForeignKey("classes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    date = Column(Date, nullable=False, default=date.today, index=True)
    present = Column(Boolean, nullable=False, default=False)
    liturgy = Column(Boolean, nullable=False, default=False)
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

    # Relationships
    church = relationship("Church")
    user_assignment = relationship("UserAssignment", back_populates="attends")
    class_ = relationship("SchoolClass", back_populates="attends")
    recorder = relationship("User", back_populates="attends")

    def __repr__(self) -> str:
        return (
            f"<Attend id={self.id} user_assignment_id={self.user_assignment_id} "
            f"class_id={self.class_id} date={self.date} present={self.present}>"
        )
