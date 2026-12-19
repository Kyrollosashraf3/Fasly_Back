"""references models: folders + their visible classes."""

from __future__ import annotations

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base

FOLDER_TABLE = "reference_folders"
FOLDER_CLASS_TABLE = "reference_folder_classes"


class ReferenceFolder(Base):
    """A folder (or subfolder) in the «مراجع» library of one church."""

    __tablename__ = FOLDER_TABLE
    __table_args__ = (
        Index("ix_reference_folders_church_parent", "church_id", "parent_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    parent_id = Column(
        Integer,
        ForeignKey(FOLDER_TABLE + ".id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    name = Column(String(255), nullable=False)
    created_by = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    parent = relationship(
        "ReferenceFolder", remote_side=[id], viewonly=True
    )
    creator = relationship("User", foreign_keys=[created_by], viewonly=True)
    classes = relationship(
        "ReferenceFolderClass",
        back_populates="folder",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<ReferenceFolder id={self.id} church={self.church_id} "
            f"parent={self.parent_id} name={self.name!r}>"
        )


class ReferenceFolderClass(Base):
    """One class that may see a folder (empty = inherit parent / all)."""

    __tablename__ = FOLDER_CLASS_TABLE
    __table_args__ = (
        UniqueConstraint("folder_id", "class_id", name="uq_reference_folder_class"),
    )

    id = Column(Integer, primary_key=True, index=True)
    folder_id = Column(
        Integer,
        ForeignKey(FOLDER_TABLE + ".id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    class_id = Column(
        Integer,
        ForeignKey("school_classes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    folder = relationship("ReferenceFolder", back_populates="classes")
    class_ = relationship("SchoolClass", foreign_keys=[class_id], viewonly=True)

    def __repr__(self) -> str:
        return f"<ReferenceFolderClass folder={self.folder_id} class={self.class_id}>"
