"""Team (فريق) - a named group of boys and servants inside one class."""

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "teams"


class Team(Base):
    """A named class group (church_id + class_id + team_name)."""

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["class_id", "church_id"],
            ["school_classes.id", "school_classes.church_id"],
            name="fk_teams_class_church",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "church_id",
            "class_id",
            "team_name",
            name="uq_teams_church_id_class_id_team_name",
        ),
        UniqueConstraint("id", "church_id", name="uq_teams_id_church"),
        Index("ix_teams_church_id_class_id", "church_id", "class_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    class_id = Column(Integer, nullable=False, index=True)
    team_name = Column(String(100), nullable=False, index=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    church = relationship("Church", viewonly=True)
    class_ = relationship(
        "SchoolClass",
        back_populates="teams",
        foreign_keys=[class_id],
        primaryjoin="Team.class_id == SchoolClass.id",
    )
    assignments = relationship(
        "TeamAssignment",
        back_populates="team",
        foreign_keys="TeamAssignment.team_id",
        primaryjoin="Team.id == TeamAssignment.team_id",
        cascade="all, delete-orphan",
    )

    @property
    def member_count(self) -> int:
        return sum(
            row.assignment.role.name == "BOY"
            for row in self.assignments
            if row.assignment is not None and row.assignment.role is not None
        )

    @property
    def teacher_count(self) -> int:
        return sum(
            row.assignment.role.name in ("TEACHER", "ADMIN")
            for row in self.assignments
            if row.assignment is not None and row.assignment.role is not None
        )

    @property
    def class_name(self) -> str | None:
        return self.class_.name if self.class_ is not None else None

    def __repr__(self) -> str:
        return (
            f"<Team id={self.id} name={self.team_name!r} "
            f"class_id={self.class_id} church_id={self.church_id}>"
        )
