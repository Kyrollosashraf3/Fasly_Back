from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "groups"


class Group(Base):
    """Servant follow-up group membership: one row per assignment pair.

    A boy may sit in several servants' groups at once (two servants sharing
    him, or a team split), so only the *pair* is unique.
    """

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["teacher_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_groups_teacher_assignment_church",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["boy_assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_groups_boy_assignment_church",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "teacher_assignment_id",
            "boy_assignment_id",
            name="uq_groups_teacher_assignment_boy_assignment",
        ),
        Index("ix_groups_boy_assignment", "boy_assignment_id"),
        Index("ix_groups_teacher_assignment", "teacher_assignment_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    teacher_assignment_id = Column(Integer, nullable=False)
    boy_assignment_id = Column(Integer, nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    church = relationship("Church", viewonly=True)
    teacher_assignment = relationship(
        "UserAssignment",
        foreign_keys=[teacher_assignment_id],
        primaryjoin="Group.teacher_assignment_id == UserAssignment.id",
    )
    boy_assignment = relationship(
        "UserAssignment",
        foreign_keys=[boy_assignment_id],
        primaryjoin="Group.boy_assignment_id == UserAssignment.id",
    )

    def __repr__(self) -> str:
        return (
            f"<Group id={self.id} teacher_assignment_id={self.teacher_assignment_id} "
            f"boy_assignment_id={self.boy_assignment_id}>"
        )
