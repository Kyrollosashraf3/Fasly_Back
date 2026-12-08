"""inventory routes: locations (أماكن تخزين الوسائل)."""

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.inventory.schemas import (
    InventoryLocationCreate,
    InventoryLocationOut,
    InventoryLocationUpdate,
)
from app.features.inventory.services import InventoryService
from app.features.user.models.user import User

router = APIRouter(tags=["Inventory"])


@router.get("/locations", response_model=list[InventoryLocationOut])
def list_locations(
    include_inactive: bool = Query(False, alias="include_inactive"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).list_locations(
        include_inactive=include_inactive
    )


@router.post(
    "/locations",
    response_model=InventoryLocationOut,
    status_code=status.HTTP_201_CREATED,
)
def create_location(
    data: InventoryLocationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).create_location(data)


@router.patch("/locations/{location_id}", response_model=InventoryLocationOut)
def update_location(
    location_id: int,
    data: InventoryLocationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).update_location(location_id, data)


@router.delete("/locations/{location_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_location(
    location_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    InventoryService(db, current_user).delete_location(location_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
