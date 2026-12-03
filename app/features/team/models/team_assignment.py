"""A person assignment linked to a team."""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, UniqueConstraint, func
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
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    team_id = Column(
        Integer,
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
    )
    assignment_id = Column(
        Integer,
        ForeignKey("user_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    church = relationship("Church")
    team = relationship("Team", back_populates="assignments")
    assignment = relationship("UserAssignment")
