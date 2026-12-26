"""Face registration and face-based attendance matching."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config.logger import get_logger
from app.core.data.common import (
    STAFF,
    commit,
    ensure_my_church,
    ensure_my_class,
    ensure_person_access,
    ensure_roles,
)
from app.features.face.engine import (
    MATCH_THRESHOLD,
    MODEL_NAME,
    FaceEngineUnavailable,
    FaceInputError,
    embedding_from_bytes,
)
from app.features.face.models.face import PersonFace
from app.features.face.schemas import (
    FaceMatchOut,
    FaceRegisterFromPhotosOut,
    FaceStatusOut,
)
from app.features.image.models.image import Image
from app.core.storage.object_storage import get_storage_backend
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment

logger = get_logger(__name__)

MAX_IMAGE_BYTES = 15 * 1024 * 1024


def _embed(data: bytes) -> list[float]:
    try:
        return embedding_from_bytes(data)
    except FaceEngineUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except FaceInputError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


class FaceService:
    def __init__(self, db: Session, user: User):
        self.db = db
        self.user = user

    # ------------------------------------------------------------- helpers
    def _staff(self) -> None:
        ensure_roles(self.user, *STAFF)

    def _person(self, person_id: int) -> Person:
        self._staff()
        person = self.db.get(Person, person_id)
        if person is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الشخص غير موجود.",
            )
        ensure_my_church(self.db, self.user, person.church_id)
        ensure_person_access(self.db, self.user, person)
        return person

    def _class(self, class_id: int) -> SchoolClass:
        self._staff()
        klass = self.db.get(SchoolClass, class_id)
        if klass is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الفصل غير موجود.",
            )
        ensure_my_class(self.db, self.user, class_id)
        return klass

    @staticmethod
    def _validate(data: bytes) -> None:
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="حجم الصورة أكبر من المسموح (15 ميجا).",
            )

    # ------------------------------------------------------------ register
    def register(self, person_id: int, data: bytes) -> FaceStatusOut:
        person = self._person(person_id)
        self._validate(data)
        vector = _embed(data)

        row = (
            self.db.query(PersonFace)
            .filter(PersonFace.person_id == person.id)
            .first()
        )
        payload = json.dumps(vector)
        now = datetime.now(timezone.utc)
        if row is None:
            row = PersonFace(
                church_id=person.church_id,
                person_id=person.id,
                embedding=payload,
                embedding_dim=len(vector),
                model_name=MODEL_NAME,
                created_by=self.user.id,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
        else:
            row.embedding = payload
            row.embedding_dim = len(vector)
            row.model_name = MODEL_NAME
            row.created_by = self.user.id
            row.updated_at = now
        commit(self.db, f"face register person_id={person.id}")
        logger.info("Face registered person_id=%s", person.id)
        return FaceStatusOut(
            assignment_id=self._boy_assignment_id(person.id, None),
            person_id=person.id,
            full_name=person.full_name,
            has_face=True,
            updated_at=row.updated_at,
        )

    def register_from_latest_photo(self, person_id: int) -> FaceStatusOut:
        """Register / refresh a person's face from his newest uploaded photo.

        Any old embedding is removed first, then the face is extracted again
        from the latest photo only. If the new photo has no usable face the
        old embedding stays untouched and the caller gets a clear error.
        """
        person = self._person(person_id)
        image = (
            self.db.query(Image)
            .filter(
                Image.person_id == person.id,
                Image.content_type.like("image/%"),
            )
            .order_by(Image.created_at.desc(), Image.id.desc())
            .first()
        )
        if image is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="مفيش صور مرفوعة للشخص ده. ارفع صورة واضحة للوجه الأول.",
            )
        storage = get_storage_backend()
        try:
            result = storage.download(image.storage_key)
        except Exception:
            result = None
        if not result:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="آخر صورة مش موجودة في التخزين. ارفع صورة جديدة.",
            )
        data, _content_type = result
        self._validate(data)
        vector = _embed(data)

        # Start over: drop the old face embedding, then store the fresh one.
        self.db.query(PersonFace).filter(
            PersonFace.person_id == person.id
        ).delete(synchronize_session=False)
        self.db.flush()
        now = datetime.now(timezone.utc)
        row = PersonFace(
            church_id=person.church_id,
            person_id=person.id,
            embedding=json.dumps(vector),
            embedding_dim=len(vector),
            model_name=MODEL_NAME,
            created_by=self.user.id,
            created_at=now,
            updated_at=now,
        )
        self.db.add(row)
        commit(self.db, f"face register from latest photo person_id={person.id}")
        logger.info(
            "Face registered from latest photo person_id=%s image_id=%s",
            person.id,
            image.id,
        )
        return FaceStatusOut(
            assignment_id=self._boy_assignment_id(person.id, None),
            person_id=person.id,
            full_name=person.full_name,
            has_face=True,
            updated_at=row.updated_at,
        )

    def register_from_photos(self, class_id: int) -> FaceRegisterFromPhotosOut:
        """Process each class boy's uploaded photos and store his face embedding."""
        klass = self._class(class_id)
        rows = (
            self.db.query(UserAssignment, Person, PersonFace)
            .join(Person, Person.id == UserAssignment.person_id)
            .join(Role, Role.id == UserAssignment.role_id)
            .outerjoin(
                PersonFace,
                (PersonFace.person_id == Person.id)
                & (PersonFace.church_id == UserAssignment.church_id),
            )
            .filter(
                UserAssignment.class_id == klass.id,
                UserAssignment.church_id == klass.church_id,
                UserAssignment.is_active.is_(True),
                Role.name == "BOY",
            )
            .order_by(Person.full_name, UserAssignment.id)
            .all()
        )
        storage = get_storage_backend()
        registered = 0
        no_photo = 0
        failed = 0
        now = datetime.now(timezone.utc)
        for _assignment, person, face in rows:
            images = (
                self.db.query(Image)
                .filter(
                    Image.person_id == person.id,
                    Image.content_type.like("image/%"),
                )
                .order_by(Image.created_at.desc(), Image.id.desc())
                .all()
            )
            if not images:
                no_photo += 1
                continue
            vector = None
            for image in images:
                try:
                    result = storage.download(image.storage_key)
                except Exception:
                    continue
                if not result:
                    continue
                data, _content_type = result
                try:
                    vector = _embed(data)
                    break
                except HTTPException as exc:
                    if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
                        raise
                    continue
            if vector is None:
                failed += 1
                continue
            payload = json.dumps(vector)
            if face is None:
                self.db.add(
                    PersonFace(
                        church_id=person.church_id,
                        person_id=person.id,
                        embedding=payload,
                        embedding_dim=len(vector),
                        model_name=MODEL_NAME,
                        created_by=self.user.id,
                        created_at=now,
                        updated_at=now,
                    )
                )
            else:
                face.embedding = payload
                face.embedding_dim = len(vector)
                face.model_name = MODEL_NAME
                face.created_by = self.user.id
                face.updated_at = now
            registered += 1
        commit(self.db, f"face register from photos class_id={klass.id}")
        logger.info(
            "Face register from photos class_id=%s registered=%s no_photo=%s failed=%s",
            klass.id,
            registered,
            no_photo,
            failed,
        )
        return FaceRegisterFromPhotosOut(
            total=len(rows),
            registered=registered,
            no_photo=no_photo,
            failed=failed,
            rows=self.class_status(klass.id),
        )

    def remove(self, person_id: int) -> None:
        person = self._person(person_id)
        row = (
            self.db.query(PersonFace)
            .filter(PersonFace.person_id == person.id)
            .first()
        )
        if row is not None:
            self.db.delete(row)
            commit(self.db, f"face delete person_id={person.id}")

    # --------------------------------------------------------------- status
    def _boy_assignment_id(self, person_id: int, class_id: int | None) -> int:
        query = (
            self.db.query(UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(
                UserAssignment.person_id == person_id,
                UserAssignment.is_active.is_(True),
                Role.name == "BOY",
            )
        )
        if class_id is not None:
            query = query.filter(UserAssignment.class_id == class_id)
        return query.scalar() or 0

    def class_status(self, class_id: int) -> list[FaceStatusOut]:
        klass = self._class(class_id)
        rows = (
            self.db.query(UserAssignment, Person, PersonFace)
            .join(Person, Person.id == UserAssignment.person_id)
            .join(Role, Role.id == UserAssignment.role_id)
            .outerjoin(
                PersonFace,
                (PersonFace.person_id == Person.id)
                & (PersonFace.church_id == UserAssignment.church_id)
                & (PersonFace.model_name == MODEL_NAME),
            )
            .filter(
                UserAssignment.class_id == klass.id,
                UserAssignment.church_id == klass.church_id,
                UserAssignment.is_active.is_(True),
                Role.name == "BOY",
            )
            .order_by(Person.full_name, UserAssignment.id)
            .all()
        )
        return [
            FaceStatusOut(
                assignment_id=assignment.id,
                person_id=person.id,
                full_name=person.full_name,
                has_face=face is not None,
                updated_at=face.updated_at if face is not None else None,
            )
            for assignment, person, face in rows
        ]

    # ---------------------------------------------------------------- match
    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        if not a or len(a) != len(b):
            return -1.0
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        if na <= 0 or nb <= 0:
            return -1.0
        return dot / (na * nb)

    def match(self, class_id: int, data: bytes) -> FaceMatchOut:
        klass = self._class(class_id)
        self._validate(data)
        probe = _embed(data)

        rows = (
            self.db.query(UserAssignment.id, Person.id, Person.full_name, PersonFace.embedding)
            .join(Person, Person.id == UserAssignment.person_id)
            .join(Role, Role.id == UserAssignment.role_id)
            .join(
                PersonFace,
                (PersonFace.person_id == Person.id)
                & (PersonFace.church_id == UserAssignment.church_id)
                & (PersonFace.model_name == MODEL_NAME),
            )
            .filter(
                UserAssignment.class_id == klass.id,
                UserAssignment.church_id == klass.church_id,
                UserAssignment.is_active.is_(True),
                Role.name == "BOY",
            )
            .all()
        )

        best = None
        best_score = -1.0
        for assignment_id, person_id, full_name, raw in rows:
            try:
                stored = json.loads(raw)
            except (TypeError, ValueError):
                continue
            score = self._cosine(probe, stored)
            if score > best_score:
                best_score = score
                best = (assignment_id, person_id, full_name, score)

        threshold = MATCH_THRESHOLD
        if best is None or best_score < threshold:
            return FaceMatchOut(
                matched=False,
                score=round(best_score, 4) if best is not None else None,
                threshold=threshold,
            )
        assignment_id, person_id, full_name, score = best
        return FaceMatchOut(
            matched=True,
            assignment_id=assignment_id,
            person_id=person_id,
            full_name=full_name,
            score=round(score, 4),
            threshold=threshold,
        )
