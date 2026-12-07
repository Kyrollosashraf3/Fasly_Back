from datetime import date

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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
    """Friday attendance of one person, recorded through a user assignment."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_attends_user_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_attends_class_church",
            ondelete="RESTRICT",
        ),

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
    user_assignment_id = Column(Integer, nullable=False, index=True)
    class_id = Column(Integer, nullable=False, index=True)
    date = Column(Date, nullable=False, default=date.today, index=True)
    # TRUE or NULL only: an unticked fact is not recorded as "false" - the
    # absent person keeps no row at all (see ``WeeklySheetService._save``).
    present = Column(Boolean, nullable=True, default=None)
    liturgy = Column(Boolean, nullable=True, default=None)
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
    user_assignment = relationship(
        "UserAssignment",
        back_populates="attends",
        foreign_keys=[user_assignment_id],
        primaryjoin="Attend.user_assignment_id == UserAssignment.id",
    )
    class_ = relationship(
        "SchoolClass",
        back_populates="attends",
        foreign_keys=[class_id],
        primaryjoin="Attend.class_id == SchoolClass.id",
    )
    recorder = relationship("User", back_populates="attends")

    def __repr__(self) -> str:
        return (
            f"<Attend id={self.id} user_assignment_id={self.user_assignment_id} "
            f"class_id={self.class_id} date={self.date} present={self.present}>"
        )
