"""Role lookup rows used by user assignments."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    apply_update,
    commit,
    ensure_role_writer,
    ensure_unique,
)
from app.features.role.models.role import Role
from app.features.role.schemas.role import RoleCreate, RoleUpdate


class RoleService(BaseService):
    """Everyone may read roles; managers may add, edit and delete them."""

    def query(self) -> Query:
        return self.db.query(Role)

    def get_all(self) -> list[Role]:
        return self.query().order_by(Role.name).all()

    def get_by_id(self, role_id: int) -> Role:
        role = self.db.get(Role, role_id)
        if role is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Role {role_id} not found.",
            )
        return role

    def create(self, data: RoleCreate) -> Role:
        ensure_role_writer(self.user)
        ensure_unique(self.db, Role, "name", data.name, label="Role")
        role = Role(name=data.name, description=data.description)
        self.db.add(role)
        commit(self.db, f"Role create name={data.name}")
        return role

    def update(self, role_id: int, data: RoleUpdate) -> Role:
        role = self.get_by_id(role_id)
        ensure_role_writer(self.user)
        fields = data.model_dump(exclude_unset=True)
        if "name" in fields and fields["name"] != role.name:
            ensure_unique(
                self.db, Role, "name", fields["name"],
                exclude_id=role_id, label="Role",
            )
        apply_update(role, data)
        commit(self.db, f"Role update id={role_id}")
        return role

    def delete(self, role_id: int) -> None:
        role = self.get_by_id(role_id)
        ensure_role_writer(self.user)
        self.db.delete(role)
        commit(self.db, f"Role delete id={role_id}")
