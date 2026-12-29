"""Images service - upload, list, download, edit note and delete.

Two targets share one table and one R2 layout:
  * ``person_id``        - photos of a person (boy / servant / any role).
  * ``lesson_assign_id`` - PDF files of one lesson distribution, visible to
    the servants assigned on it.

Every role in scope may upload a photo for a person with a note (a boy only
on his own person row). Files of a lesson distribution are uploaded by the
class planner or a servant assigned on that distribution.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.orm import Query, joinedload

from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    can_see_class_plan,
    commit,
    deny,
    ensure_class_planner,
    ensure_my_church,
    ensure_person_access,
    is_manager,
    is_only_boy,
    is_unrestricted,
    lesson_class,
)
from app.core.storage.object_storage import (
    build_storage_key,
    get_storage_backend,
    validate_upload_file,
)
from app.features.image.models.image import Image
from app.features.image.schemas.image import ImageUpdate
from app.features.lessons.models.lesson_assign import LessonAssign
from app.features.lessons.models.mission import Mission
from app.features.person.models.person import Person
from app.features.reference.access import (
    ensure_folder_reader,
    ensure_folder_writer,
)
from app.features.reference.models.reference import ReferenceFolder
from app.features.user_assignment.models.user_assignment import UserAssignment

logger = get_logger(__name__)


def latest_person_images(db, person_ids) -> dict[int, Image]:
    """Newest image per person id (one query, ordered newest first)."""
    ids = sorted({int(item) for item in person_ids if item is not None})
    if not ids:
        return {}
    rows = (
        db.query(Image)
        .filter(
            Image.person_id.in_(ids),
            Image.content_type.like("image/%"),
        )
        .order_by(Image.person_id, Image.created_at.desc(), Image.id.desc())
        .all()
    )
    latest: dict[int, Image] = {}
    for row in rows:
        latest.setdefault(row.person_id, row)
    return latest


class ImageService(BaseService):
    # ------------------------------------------------------------ lookups
    def _image_query(self) -> Query:
        return self.db.query(Image).options(
            joinedload(Image.uploader),
            joinedload(Image.lesson_assign).joinedload(LessonAssign.lesson),
            joinedload(Image.reference_folder),
        )

    def _person(self, person_id: int) -> Person:
        person = self.db.get(Person, person_id)
        if person is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الشخص غير موجود.",
            )
        ensure_my_church(self.db, self.user, person.church_id)
        ensure_person_access(self.db, self.user, person)
        return person

    def _assignment(self, assign_id: int) -> LessonAssign:
        assignment = (
            self.db.query(LessonAssign)
            .options(joinedload(LessonAssign.lesson))
            .filter(LessonAssign.id == assign_id)
            .first()
        )
        if assignment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="التوزيع غير موجود.",
            )
        return assignment

    def _is_assigned_teacher(self, assignment: LessonAssign) -> bool:
        if self.user.person_id is None:
            return False
        return (
            self.db.query(Mission.id)
            .join(
                UserAssignment,
                Mission.teacher_user_assign_id == UserAssignment.id,
            )
            .filter(
                Mission.lesson_assign_id == assignment.id,
                UserAssignment.person_id == self.user.person_id,
                UserAssignment.church_id == assignment.lesson.church_id,
            )
            .first()
            is not None
        )

    def _ensure_assignment_reader(self, assignment: LessonAssign) -> None:
        lesson_class(self.db, self.user, assignment.class_id)
        if is_unrestricted(self.user) or self._is_assigned_teacher(assignment):
            return
        can_see_class_plan(self.db, self.user, assignment.class_id)

    def _ensure_assignment_writer(self, assignment: LessonAssign) -> None:
        lesson_class(self.db, self.user, assignment.class_id)
        if is_unrestricted(self.user) or self._is_assigned_teacher(assignment):
            return
        ensure_class_planner(self.db, self.user, assignment.class_id)

    def _image(self, image_id: UUID) -> Image:
        record = self._image_query().filter(Image.id == image_id).first()
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الملف غير موجود.",
            )
        return record

    def _folder(self, folder_id: int) -> ReferenceFolder:
        folder = self.db.get(ReferenceFolder, folder_id)
        if folder is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الفولدر غير موجود.",
            )
        return folder

    def _ensure_reader(self, record: Image) -> None:
        if record.person_id is not None:
            self._person(record.person_id)
            return
        if record.reference_folder_id is not None:
            ensure_folder_reader(self.db, self.user, record.reference_folder)
            return
        self._ensure_assignment_reader(record.lesson_assign)

    def _ensure_delete(self, record: Image) -> None:
        if record.user_id is not None and record.user_id == self.user_id:
            return
        if record.person_id is not None:
            self._person(record.person_id)
            # Staff who can see the person (servant of his class, amin,
            # abona, super admin) may delete a boy's photo; a boy can only
            # delete photos he uploaded himself.
            if not is_only_boy(self.user):
                return
            deny("حذف الصور متاح للخادم أو الأمين أو صاحب الصورة.")
        if record.reference_folder_id is not None:
            ensure_folder_writer(self.db, self.user, record.reference_folder)
            return
        assignment = record.lesson_assign
        lesson_class(self.db, self.user, assignment.class_id)
        ensure_class_planner(self.db, self.user, assignment.class_id)

    # ------------------------------------------------------------- storing
    async def _store(
        self,
        *,
        files: list[UploadFile],
        note: str | None,
        church_id: int,
        entity_type: str,
        entity_id: int,
        person_id: int | None = None,
        lesson_assign_id: int | None = None,
        reference_folder_id: int | None = None,
    ) -> list[Image]:
        if not files:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="لازم تختار ملف واحد على الأقل.",
            )
        validated = []
        for upload in files:
            content, content_type, file_size = await validate_upload_file(upload)
            validated.append(
                (upload.filename or "upload", content, content_type, file_size)
            )

        storage = get_storage_backend()
        clean_note = (note or "").strip() or None
        created: list[Image] = []
        for file_name, content, content_type, file_size in validated:
            storage_key = build_storage_key(
                church_id=church_id,
                entity_type=entity_type,
                entity_id=str(entity_id),
                file_name=file_name,
            )
            try:
                image_url = storage.upload(
                    storage_key=storage_key,
                    content=content,
                    content_type=content_type,
                )
            except HTTPException:
                raise
            except Exception:
                logger.error(
                    "Object storage upload failed: type=%s entity_id=%s "
                    "file='%s' key='%s' user_id=%s",
                    entity_type,
                    entity_id,
                    file_name,
                    storage_key,
                    self.user_id,
                    exc_info=True,
                )
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="تعذّر رفع الملف إلى التخزين. حاول تاني.",
                ) from None
            record = Image(
                church_id=church_id,
                user_id=self.user_id,
                person_id=person_id,
                lesson_assign_id=lesson_assign_id,
                reference_folder_id=reference_folder_id,
                note=clean_note,
                file_name=file_name,
                content_type=content_type,
                file_size=file_size,
                storage_key=storage_key,
                image_url=image_url,
            )
            self.db.add(record)
            created.append(record)

        try:
            self.db.commit()
            for record in created:
                self.db.refresh(record)
        except Exception:
            self.db.rollback()
            logger.error(
                "Image upload commit failed: type=%s entity_id=%s stored=%d "
                "user_id=%s",
                entity_type,
                entity_id,
                len(created),
                self.user_id,
                exc_info=True,
            )
            raise
        logger.info(
            "Image upload complete type=%s entity_id=%s stored=%d user_id=%s",
            entity_type,
            entity_id,
            len(created),
            self.user_id,
        )
        return created

    async def upload_for_person(
        self,
        person_id: int,
        files: list[UploadFile],
        note: str | None = None,
    ) -> list[Image]:
        person = self._person(person_id)
        return await self._store(
            files=files,
            note=note,
            church_id=person.church_id,
            entity_type="person",
            entity_id=person.id,
            person_id=person.id,
        )

    async def upload_for_assignment(
        self,
        assign_id: int,
        files: list[UploadFile],
        note: str | None = None,
    ) -> list[Image]:
        assignment = self._assignment(assign_id)
        self._ensure_assignment_writer(assignment)
        return await self._store(
            files=files,
            note=note,
            church_id=assignment.lesson.church_id,
            entity_type="lesson_assign",
            entity_id=assignment.id,
            lesson_assign_id=assignment.id,
        )

    # ------------------------------------------------------------ listing
    def list_for_person(self, person_id: int) -> list[Image]:
        person = self._person(person_id)
        return (
            self._image_query()
            .filter(Image.person_id == person.id)
            .order_by(Image.created_at, Image.id)
            .all()
        )

    def list_for_assignment(self, assign_id: int) -> list[Image]:
        assignment = self._assignment(assign_id)
        self._ensure_assignment_reader(assignment)
        return (
            self._image_query()
            .filter(Image.lesson_assign_id == assignment.id)
            .order_by(Image.created_at, Image.id)
            .all()
        )

    async def upload_for_folder(
        self,
        folder_id: int,
        files: list[UploadFile],
        note: str | None = None,
    ) -> list[Image]:
        folder = self._folder(folder_id)
        ensure_folder_writer(self.db, self.user, folder)
        return await self._store(
            files=files,
            note=note,
            church_id=folder.church_id,
            entity_type="reference_folder",
            entity_id=folder.id,
            reference_folder_id=folder.id,
        )

    def list_for_folder(self, folder_id: int) -> list[Image]:
        folder = self._folder(folder_id)
        ensure_folder_reader(self.db, self.user, folder)
        return (
            self._image_query()
            .filter(Image.reference_folder_id == folder.id)
            .order_by(Image.created_at, Image.id)
            .all()
        )

    # ------------------------------------------------------------- update
    def update(self, image_id: UUID, data: ImageUpdate) -> Image:
        record = self._image(image_id)
        self._ensure_reader(record)
        fields = data.model_dump(exclude_unset=True)
        if "note" in fields:
            note = fields["note"]
            record.note = (note or "").strip() or None
        commit(self.db, f"Image update id={image_id}")
        self.db.refresh(record)
        return record

    # ----------------------------------------------------------- download
    def download(self, image_id: UUID) -> tuple[bytes, str, Image]:
        record = self._image(image_id)
        self._ensure_reader(record)
        storage = get_storage_backend()
        result = storage.download(record.storage_key)
        if result is None:
            logger.warning(
                "Image download missing object id=%s key='%s'",
                image_id,
                record.storage_key,
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الملف مش موجود في التخزين.",
            )
        content, content_type = result
        return content, content_type or record.content_type, record

    # ------------------------------------------------------------- delete
    def delete(self, image_id: UUID) -> None:
        record = self._image(image_id)
        self._ensure_delete(record)
        storage = get_storage_backend()
        try:
            storage.delete(record.storage_key)
        except Exception:
            logger.warning(
                "Object storage delete failed for key='%s' "
                "(metadata removal will continue)",
                record.storage_key,
                exc_info=True,
            )
        self.db.delete(record)
        try:
            self.db.commit()
        except Exception:
            self.db.rollback()
            logger.error(
                "Image delete failed: id=%s user_id=%s",
                image_id,
                self.user_id,
                exc_info=True,
            )
            raise
        logger.info("Image deleted id=%s name='%s'", image_id, record.file_name)
