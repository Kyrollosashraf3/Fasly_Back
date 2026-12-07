"""A person assignment linked to a team.

The church is implied by the team (``teams.church_id``), so this table carries
no ``church_id`` of its own.
"""

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base


class TeamAssignment(Base):
    __tablename__ = "team_assignments"
    __table_args__ = (
        UniqueConstraint(
            "team_id",
            "assignment_id",
            name="uq_team_assignments_team_assignment",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(
        Integer,
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    assignment_id = Column(
        Integer,
        ForeignKey("user_assigns.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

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
