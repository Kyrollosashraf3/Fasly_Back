"""images - files stored in Cloudflare R2, metadata kept in PostgreSQL.

An image belongs to exactly one target:
  * a person (``person_id``) - photos of a boy / servant,
  * a lesson distribution (``lesson_assign_id``) - PDFs for the servant,
  * a reference folder (``reference_folder_id``) - files in «مراجع».
"""

import uuid

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.database import Base

TABLE = "images"


class Image(Base):
    __tablename__ = TABLE
    __table_args__ = (
        CheckConstraint(
            "(CASE WHEN person_id IS NOT NULL THEN 1 ELSE 0 END"
            " + CASE WHEN lesson_assign_id IS NOT NULL THEN 1 ELSE 0 END"
            " + CASE WHEN reference_folder_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
            name="ck_images_one_target",
        ),
        Index("ix_images_person", "person_id"),
        Index("ix_images_lesson_assign", "lesson_assign_id"),
        Index("ix_images_reference_folder", "reference_folder_id"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True,
    )
    church_id = Column(
        Integer,
        ForeignKey("churches.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    person_id = Column(
        Integer,
        ForeignKey("persons.id", ondelete="CASCADE"),
        nullable=True,
    )
    lesson_assign_id = Column(
        Integer,
        ForeignKey("lesson_assign.id", ondelete="CASCADE"),
        nullable=True,
    )
    reference_folder_id = Column(
        Integer,
        ForeignKey("reference_folders.id", ondelete="CASCADE"),
        nullable=True,
    )
    note = Column(Text, nullable=True)
    file_name = Column(String(500), nullable=False)
    content_type = Column(String(100), nullable=False)
    file_size = Column(BigInteger, nullable=False)
    storage_key = Column(String(500), nullable=False, unique=True, index=True)
    image_url = Column(String(1000), nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    church = relationship("Church", viewonly=True)
    uploader = relationship("User", viewonly=True)
    person = relationship("Person", viewonly=True)
    lesson_assign = relationship("LessonAssign", viewonly=True)
    reference_folder = relationship("ReferenceFolder", viewonly=True)

    @property
    def uploader_name(self) -> str | None:
        if self.uploader is None or self.uploader.person is None:
            return None
        return self.uploader.person.full_name

    def __repr__(self) -> str:
        return (
            f"<Image id={self.id} person={self.person_id} "
            f"assign={self.lesson_assign_id} folder={self.reference_folder_id} "
            f"name={self.file_name!r}>"
        )
