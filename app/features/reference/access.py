"""Visibility + permission helpers for the «مراجع» folders.

A folder's class scope is its own class list; when empty it inherits the
nearest ancestor's scope; an empty root scope means «every class in the
church». Only class amin / stage amin (and the platform owner) may create
folders and upload files.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.core.data.common import (
    deny,
    effective_role_enums,
    ensure_my_church,
    is_unrestricted,
    my_class_ids,
)
from app.features.reference.models.reference import ReferenceFolder
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.models.enums import RoleEnum

REFERENCE_WRITER_ROLES = (RoleEnum.ADMIN, RoleEnum.GENERAL_ADMIN)


def ensure_reference_writer(user: User) -> None:
    if is_unrestricted(user):
        return
    if effective_role_enums(user) & set(REFERENCE_WRITER_ROLES):
        return
    deny("إنشاء الفولدرات ورفع الملفات متاح لأمين الفصل أو أمين المرحلة.")


def folders_for_church(db: Session, church_id: int) -> list[ReferenceFolder]:
    return (
        db.query(ReferenceFolder)
        .options(joinedload(ReferenceFolder.classes))
        .filter(ReferenceFolder.church_id == church_id)
        .order_by(ReferenceFolder.name, ReferenceFolder.id)
        .all()
    )


def effective_scopes(folders: list[ReferenceFolder]) -> dict[int, set[int]]:
    """Effective visible class ids per folder id (empty set = all classes)."""
    own = {folder.id: {row.class_id for row in folder.classes} for folder in folders}
    parent = {folder.id: folder.parent_id for folder in folders}
    effective: dict[int, set[int]] = {}

    def resolve(folder_id: int) -> set[int]:
        if folder_id in effective:
            return effective[folder_id]
        if own.get(folder_id):
            result = set(own[folder_id])
        elif parent.get(folder_id) in own:
            result = resolve(parent[folder_id])
        else:
            result = set()
        effective[folder_id] = result
        return result

    for folder in folders:
        resolve(folder.id)
    return effective


def folder_visible(
    scope: set[int],
    mine: set[int] | None,
    *,
    unrestricted: bool,
    abona: bool,
) -> bool:
    if unrestricted or abona:
        return True
    if not scope:
        return True
    if mine is None:
        return True
    return bool(scope & mine)


def ensure_folder_reader(db: Session, user: User, folder: ReferenceFolder) -> None:
    ensure_my_church(db, user, folder.church_id)
    folders = folders_for_church(db, folder.church_id)
    scopes = effective_scopes(folders)
    ids = my_class_ids(db, user)
    mine = None if ids is None else set(ids)
    if not folder_visible(
        scopes.get(folder.id, set()),
        mine,
        unrestricted=is_unrestricted(user),
        abona=RoleEnum.ABONA in effective_role_enums(user),
    ):
        deny("الفولدر ده مش متاح للفصول بتاعتك.")


def ensure_folder_writer(db: Session, user: User, folder: ReferenceFolder) -> None:
    ensure_reference_writer(user)
    ensure_folder_reader(db, user, folder)


def validate_class_ids(
    db: Session,
    user: User,
    church_id: int,
    class_ids: list[int],
    *,
    allow_empty: bool,
) -> list[int]:
    ids = sorted({int(item) for item in class_ids if item is not None})
    if not ids:
        if not allow_empty and not is_unrestricted(user):
            deny("اختار الفصول اللي الفولدر يظهر لها.")
        return []
    rows = (
        db.query(SchoolClass.id)
        .filter(SchoolClass.id.in_(ids), SchoolClass.church_id == church_id)
        .all()
    )
    if len(rows) != len(ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="فيه فصل مش موجود في الكنيسة دي.",
        )
    if not is_unrestricted(user):
        mine = my_class_ids(db, user)
        if mine is not None and set(ids) - set(mine):
            deny("مش مسموح تخصّص الفولدر لفصول مش بتاعتك.")
    return ids
