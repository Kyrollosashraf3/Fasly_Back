"""Service years + annual promotion endpoints."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.promotion.schemas import (
    CloseServantsOut,
    CloseServantsRequest,
    PromotionBatchOut,
    PromotionCommitOut,
    PromotionCommitRequest,
    PromotionPreviewOut,
    PromotionPreviewRequest,
    ServiceYearCreate,
    ServiceYearOut,
    ServiceYearUpdate,
)
from app.features.promotion.services import PromotionService, ServiceYearService
from app.features.user.models.user import User

service_years_router = APIRouter(prefix="/service-years", tags=["Service Years"])
promotions_router = APIRouter(prefix="/promotions", tags=["Promotions"])


@service_years_router.get("", response_model=list[ServiceYearOut])
def list_service_years(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ServiceYearService(db, current_user).list()


@service_years_router.post(
    "", response_model=ServiceYearOut, status_code=status.HTTP_201_CREATED
)
def create_service_year(
    data: ServiceYearCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ServiceYearService(db, current_user).create(data)


@service_years_router.patch("/{year_id}", response_model=ServiceYearOut)
def update_service_year(
    year_id: int,
    data: ServiceYearUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ServiceYearService(db, current_user).update(year_id, data)


@promotions_router.post("/preview", response_model=PromotionPreviewOut)
def preview_promotion(
    data: PromotionPreviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PromotionService(db, current_user).preview(data)


@promotions_router.post("/commit", response_model=PromotionCommitOut)
def commit_promotion(
    data: PromotionCommitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PromotionService(db, current_user).commit(data)


@promotions_router.post("/servants/close", response_model=CloseServantsOut)
def close_servants(
    data: CloseServantsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PromotionService(db, current_user).close_servants(data)


@promotions_router.get("/past-years")
def list_past_years(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PromotionService(db, current_user).past_years()


@promotions_router.get("/past-years/{year_id}")
def past_year_detail(
    year_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PromotionService(db, current_user).past_year_detail(year_id)


@promotions_router.get("/batches", response_model=list[PromotionBatchOut])
def list_batches(
    church_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PromotionService(db, current_user).batches(church_id)
