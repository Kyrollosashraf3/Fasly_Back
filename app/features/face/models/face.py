from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "person_faces"


class PersonFace(Base):
    """Face embedding (ArcFace, JSON list of floats) of one person.

    One row per person: registering again replaces the old embedding instead of
    keeping several samples, so a face match always reads the latest capture.
    """

    __tablename__ = TABLE
    __table_args__ = (
        ForeignKeyConstraint(
            ["person_id", "church_id"],
            ["persons.id", "persons.church_id"],
            name="fk_person_faces_person_church",
            ondelete="CASCADE",
        ),
        UniqueConstraint("person_id", name="uq_person_faces_person"),
        Index("ix_person_faces_church_id", "church_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    person_id = Column(Integer, nullable=False, index=True)
    embedding = Column(Text, nullable=False)
    embedding_dim = Column(Integer, nullable=False, default=512)
    model_name = Column(String(64), nullable=True)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    person = relationship("Person", viewonly=True)
    church = relationship("Church", viewonly=True)
