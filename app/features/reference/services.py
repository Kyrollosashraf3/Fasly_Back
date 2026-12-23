"""Reference folders service — «مراجع» library per church."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import commit, deny, is_unrestricted
from app.core.storage.object_storage import get_storage_backend
from app.features.image.models.image import Image
from app.features.reference.access import (
    effective_scopes,
    ensure_folder_reader,
    ensure_folder_writer,
    ensure_reference_writer,
    folders_for_church,
    folder_visible,
    validate_class_ids,
)
from app.features.reference.models.reference import (
    ReferenceFolder,
    ReferenceFolderClass,
)
from app.features.reference.schemas.reference import FolderCreate, FolderUpdate
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.core.data.common import effective_role_enums, my_class_ids
from app.models.enums import RoleEnum

logger = get_logger(__name__)


class ReferenceService(BaseService):
    def church_id(self) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if selected is not None:
                return int(selected)
            # أمين عام/سوبر أدمن بدون كنيسة مختارة: اختر أول كنيسة تلقائيًا.
            first = self.db.query(SchoolClass.church_id).first()
            # fall back to the churches table if there are no classes yet
            if first is None:
                from app.features.church.models.church import Church

                church = self.db.query(Church).order_by(Church.id).first()
                if church is None:
                    deny("لا توجد كنيسة.")
                return int(church.id)
            return int(first[0])
        if self.user.church_id is None:
            deny("الحساب غير مرتبط بكنيسة.")
        return int(self.user.church_id)

    def _folder(self, folder_id: int) -> ReferenceFolder:
        folder = (
            self.db.query(ReferenceFolder)
            .options(
                joinedload(ReferenceFolder.classes),
                joinedload(ReferenceFolder.creator),
            )
            .filter(ReferenceFolder.id == folder_id)
            .first()
        )
        if folder is None or folder.church_id != self.church_id():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الفولدر غير موجود.",
            )
        return folder

    def _class_names(self, church_id: int) -> dict[int, str]:
        return {
            row.id: row.name
            for row in self.db.query(SchoolClass)
            .filter(SchoolClass.church_id == church_id)
            .all()
        }

    def _file_counts(self, church_id: int) -> dict[int, int]:
        rows = (
            self.db.query(Image.reference_folder_id, func.count(Image.id))
            .filter(
                Image.church_id == church_id,
                Image.reference_folder_id.isnot(None),
            )
            .group_by(Image.reference_folder_id)
            .all()
        )
        return {folder_id: count for folder_id, count in rows}

    def _out(
        self,
        folder: ReferenceFolder,
        *,
        scopes: dict[int, set[int]],
        names: dict[int, str],
        counts: dict[int, int],
    ) -> dict:
        own = sorted({row.class_id for row in folder.classes})
        effective = sorted(scopes.get(folder.id, set()))
        return {
            "id": folder.id,
            "church_id": folder.church_id,
            "parent_id": folder.parent_id,
            "name": folder.name,
            "class_ids": own,
            "class_names": [names.get(item, str(item)) for item in own],
            "effective_class_ids": effective,
            "effective_class_names": [
                names.get(item, str(item)) for item in effective
            ],
            "file_count": counts.get(folder.id, 0),
            "created_by": folder.created_by,
            "created_by_name": folder.creator.display_name
            if folder.creator
            else None,
            "created_at": folder.created_at,
            "updated_at": folder.updated_at,
        }

    def list_folders(self) -> list[dict]:
        church_id = self.church_id()
        folders = folders_for_church(self.db, church_id)
        scopes = effective_scopes(folders)
        ids = my_class_ids(self.db, self.user)
        mine = None if ids is None else set(ids)
        unrestricted = is_unrestricted(self.user)
        abona = RoleEnum.ABONA in effective_role_enums(self.user)
        names = self._class_names(church_id)
        counts = self._file_counts(church_id)
        return [
            self._out(folder, scopes=scopes, names=names, counts=counts)
            for folder in folders
            if folder_visible(
                scopes.get(folder.id, set()),
                mine,
                unrestricted=unrestricted,
                abona=abona,
            )
        ]

    def _ensure_parent_scope(
        self,
        parent: ReferenceFolder | None,
        class_ids: list[int],
    ) -> None:
        """الفولدر الفرعي يختار من فصول أبوه بس."""
        if parent is None or not class_ids:
            return
        folders = folders_for_church(self.db, parent.church_id)
        allowed = effective_scopes(folders).get(parent.id) or set()
        # مجموعة فاضية = الأب لكل الفصول، فمفيش قيد.
        if allowed and not set(class_ids) <= allowed:
            deny("اختار فصول الفولدر الأب بس.")

    def search(self, query: str, limit: int = 100) -> dict:
        """بحث بالاسم في الفولدرات والملفات المرئية للمستخدم.

        يطابق اسم الفولدر واسم الملف والملاحظة (عنوان الملف)، ويرجع بس
        الفولدرات اللي المستخدم شايفها بنفس قواعد القائمة.
        """
        term = (query or "").strip()
        if not term:
            return {"folders": [], "files": []}
        church_id = self.church_id()
        folders = folders_for_church(self.db, church_id)
        scopes = effective_scopes(folders)
        ids = my_class_ids(self.db, self.user)
        mine = None if ids is None else set(ids)
        unrestricted = is_unrestricted(self.user)
        abona = RoleEnum.ABONA in effective_role_enums(self.user)
        names = self._class_names(church_id)
        counts = self._file_counts(church_id)
        visible = [
            folder
            for folder in folders
            if folder_visible(
                scopes.get(folder.id, set()),
                mine,
                unrestricted=unrestricted,
                abona=abona,
            )
        ]
        by_id = {folder.id: folder for folder in visible}
        needle = term.casefold()
        folder_hits = [
            self._out(folder, scopes=scopes, names=names, counts=counts)
            for folder in visible
            if needle in (folder.name or "").casefold()
        ][:limit]
        if not by_id:
            return {"folders": folder_hits, "files": []}
        like = f"%{term}%"
        rows = (
            self.db.query(Image)
            .options(
                joinedload(Image.uploader).joinedload(User.person),
            )
            .filter(
                Image.church_id == church_id,
                Image.reference_folder_id.in_(sorted(by_id)),
                or_(Image.file_name.ilike(like), Image.note.ilike(like)),
            )
            .order_by(Image.created_at.desc(), Image.id.desc())
            .limit(limit)
            .all()
        )
        files = [
            {
                "id": str(row.id),
                "folder_id": row.reference_folder_id,
                "folder_name": by_id[row.reference_folder_id].name,
                "file_name": row.file_name,
                "note": row.note,
                "content_type": row.content_type,
                "file_size": row.file_size,
                "image_url": row.image_url,
                "storage_key": row.storage_key,
                "is_image": (row.content_type or "").startswith("image/"),
                "uploader_name": row.uploader_name,
                "created_at": row.created_at,
            }
            for row in rows
        ]
        return {"folders": folder_hits, "files": files}

    def create_folder(self, data: FolderCreate) -> dict:
        ensure_reference_writer(self.user)
        church_id = self.church_id()
        parent = None
        if data.parent_id is not None:
            parent = self.db.get(ReferenceFolder, data.parent_id)
            if parent is None or parent.church_id != church_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="الفولدر الأب غير موجود.",
                )
            ensure_folder_writer(self.db, self.user, parent)
        class_ids = validate_class_ids(
            self.db,
            self.user,
            church_id,
            data.class_ids,
            allow_empty=parent is not None,
        )
        self._ensure_parent_scope(parent, class_ids)
        folder = ReferenceFolder(
            church_id=church_id,
            parent_id=data.parent_id,
            name=data.name,
            created_by=self.user_id,
        )
        self.db.add(folder)
        self.db.flush()
        for class_id in class_ids:
            self.db.add(ReferenceFolderClass(folder_id=folder.id, class_id=class_id))
        commit(self.db, f"Reference folder create name={data.name}")
        return self._single_out(folder.id)

    def update_folder(self, folder_id: int, data: FolderUpdate) -> dict:
        folder = self._folder(folder_id)
        ensure_folder_writer(self.db, self.user, folder)
        fields = data.model_fields_set
        if "name" in fields and data.name is not None:
            folder.name = data.name
        if "class_ids" in fields and data.class_ids is not None:
            class_ids = validate_class_ids(
                self.db,
                self.user,
                folder.church_id,
                data.class_ids,
                allow_empty=folder.parent_id is not None,
            )
            parent = (
                self.db.get(ReferenceFolder, folder.parent_id)
                if folder.parent_id is not None
                else None
            )
            self._ensure_parent_scope(parent, class_ids)
            self.db.query(ReferenceFolderClass).filter(
                ReferenceFolderClass.folder_id == folder.id
            ).delete(synchronize_session=False)
            for class_id in class_ids:
                self.db.add(
                    ReferenceFolderClass(folder_id=folder.id, class_id=class_id)
                )
        commit(self.db, f"Reference folder update id={folder_id}")
        return self._single_out(folder_id)

    def _single_out(self, folder_id: int) -> dict:
        folder = self._folder(folder_id)
        church_id = folder.church_id
        folders = folders_for_church(self.db, church_id)
        return self._out(
            folder,
            scopes=effective_scopes(folders),
            names=self._class_names(church_id),
            counts=self._file_counts(church_id),
        )

    def delete_folder(self, folder_id: int) -> None:
        folder = self._folder(folder_id)
        ensure_folder_writer(self.db, self.user, folder)
        folders = folders_for_church(self.db, folder.church_id)
        # The folder and every descendant go together (ON DELETE CASCADE).
        doomed = {folder.id}
        changed = True
        while changed:
            changed = False
            for row in folders:
                if row.parent_id in doomed and row.id not in doomed:
                    doomed.add(row.id)
                    changed = True
        keys = [
            key
            for (key,) in self.db.query(Image.storage_key)
            .filter(Image.reference_folder_id.in_(sorted(doomed)))
            .all()
        ]
        if keys:
            try:
                storage = get_storage_backend()
                for key in keys:
                    try:
                        storage.delete(key)
                    except Exception:
                        logger.warning(
                            "Object storage delete failed for key='%s'", key
                        )
            except Exception:
                logger.warning(
                    "Storage unavailable while deleting reference folder id=%s",
                    folder_id,
                    exc_info=True,
                )
        self.db.delete(folder)
        commit(self.db, f"Reference folder delete id={folder_id}")
        self.db.expire_all()
        if keys or doomed:
            logger.info(
                "Reference folder deleted id=%s folders=%d files=%d",
                folder_id,
                len(doomed),
                len(keys),
            )
