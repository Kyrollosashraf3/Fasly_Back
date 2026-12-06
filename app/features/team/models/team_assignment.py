"""A person assignment linked to a team within the same church."""

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base


class TeamAssignment(Base):
    __tablename__ = "team_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["team_id", "church_id"],
            ["teams.id", "teams.church_id"],
            name="fk_team_assignments_team_church",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["assignment_id", "church_id"],
            ["user_assigns.id", "user_assigns.church_id"],
            name="fk_team_assignments_assignment_church",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "team_id",
            "assignment_id",
            name="uq_team_assignments_team_assignment",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    team_id = Column(Integer, nullable=False)
    assignment_id = Column(Integer, nullable=False, index=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    church = relationship("Church", viewonly=True)
    team = relationship(
        "Team",
        back_populates="assignments",
        foreign_keys=[team_id],
        primaryjoin="TeamAssignment.team_id == Team.id",
    )
    assignment = relationship(
        "UserAssignment",
        back_populates="team_assignments",
        foreign_keys=[assignment_id],
        primaryjoin="TeamAssignment.assignment_id == UserAssignment.id",
    )
