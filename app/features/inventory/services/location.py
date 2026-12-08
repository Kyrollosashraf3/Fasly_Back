"""inventory: location service methods (أماكن تخزين الوسائل)."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func

from app.core.data.common import commit, ensure_inventory_reader, ensure_inventory_staff, scope_church
from app.features.inventory.models import InventoryItem, InventoryLocation
from app.features.inventory.schemas import (
    InventoryLocationCreate,
    InventoryLocationUpdate,
)

from ._shared import *  # noqa: F401,F403


class InventoryLocationMixin:
    @staticmethod
    def _location_data(location: InventoryLocation, items_count: int = 0) -> dict:
        return {
            "id": location.id,
            "name": location.name,
            "note": location.note,
            "is_active": location.is_active,
            "created_at": location.created_at,
            "items_count": items_count,
        }

    def _items_per_location(self) -> dict[int, int]:
        rows = (
            scope_church(
                self.db.query(InventoryItem.location_id, func.count(InventoryItem.id)),
                InventoryItem,
                self.user,
            )
            .filter(
                InventoryItem.church_id == self.church_id(),
                InventoryItem.is_active.is_(True),
                InventoryItem.location_id.is_not(None),
            )
            .group_by(InventoryItem.location_id)
            .all()
        )
        return {int(location_id): int(count) for location_id, count in rows}

    def _ensure_unique_location_name(
        self, name: str, *, exclude_id: int | None = None
    ) -> None:
        query = scope_church(
            self.db.query(InventoryLocation.id), InventoryLocation, self.user
        ).filter(
            InventoryLocation.church_id == self.church_id(),
            func.lower(InventoryLocation.name) == name.strip().lower(),
        )
        if exclude_id is not None:
            query = query.filter(InventoryLocation.id != exclude_id)
        if query.first() is not None:
            raise HTTPException(status_code=409, detail="يوجد مكان بنفس الاسم.")

    def list_locations(self, *, include_inactive: bool = False) -> list[dict]:
        ensure_inventory_reader(self.db, self.user, self.church_id())
        query = scope_church(
            self.db.query(InventoryLocation), InventoryLocation, self.user
        ).filter(InventoryLocation.church_id == self.church_id())
        if not include_inactive:
            query = query.filter(InventoryLocation.is_active.is_(True))
        rows = query.order_by(InventoryLocation.name, InventoryLocation.id).all()
        counts = self._items_per_location()
        return [self._location_data(row, counts.get(row.id, 0)) for row in rows]

    def create_location(self, data: InventoryLocationCreate) -> dict:
        ensure_inventory_staff(self.db, self.user, self.church_id())
        name = data.name.strip()
        self._ensure_unique_location_name(name)
        location = InventoryLocation(
            church_id=self.church_id(), name=name, note=data.note
        )
        self.db.add(location)
        self._commit_conflict("create inventory location", "يوجد مكان بنفس الاسم.")
        self.db.refresh(location)
        return self._location_data(location)

    def update_location(
        self, location_id: int, data: InventoryLocationUpdate
    ) -> dict:
        ensure_inventory_staff(self.db, self.user, self.church_id())
        location = self._location(location_id)
        fields = data.model_dump(exclude_unset=True)
        if fields.get("name") is not None:
            name = fields["name"].strip()
            self._ensure_unique_location_name(name, exclude_id=location.id)
            location.name = name
        if "note" in fields:
            location.note = fields["note"]
        if fields.get("is_active") is not None:
            location.is_active = fields["is_active"]
        self._commit_conflict("update inventory location", "يوجد مكان بنفس الاسم.")
        self.db.refresh(location)
        return self._location_data(location, self._items_per_location().get(location.id, 0))

    def delete_location(self, location_id: int) -> None:
        ensure_inventory_staff(self.db, self.user, self.church_id())
        location = self._location(location_id)
        if location.is_active:
            # أرشيف بدل حذف حقيقي: الحركات القديمة والأصناف بتشير للمكان.
            location.is_active = False
            commit(self.db, f"archive inventory location id={location_id}")
