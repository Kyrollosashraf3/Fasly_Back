"""SaaS endpoints: plans, church subscriptions and the feature catalogue."""

from datetime import date

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.saas.catalog import FEATURES
from app.features.saas.models.plan import Plan
from app.features.saas.schemas.plan import (
    ActivatePlanRequest,
    PlanCreate,
    PlanResponse,
    PlanUpdate,
    SubscriptionResponse,
)
from app.features.saas.services import PlanService, SubscriptionService
from app.features.user.models.user import User

router = APIRouter(prefix="/saas", tags=["SaaS"])


@router.get("/features")
def list_features():
    """The feature catalogue, so the UI can build a plan form."""
    return [
        {"key": key, "label": label, "note": note} for key, label, note in FEATURES
    ]


@router.get("/plans/public", response_model=list[PlanResponse])
def public_plans(db: Session = Depends(get_db)):
    """Active packages for the public pricing page - no login needed."""
    return (
        db.query(Plan)
        .filter(Plan.is_active.is_(True))
        .order_by(Plan.billing_period, Plan.price, Plan.id)
        .all()
    )


@router.get("/plans", response_model=list[PlanResponse])
def list_plans(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PlanService(db, current_user).list()


@router.post("/plans", response_model=PlanResponse, status_code=status.HTTP_201_CREATED)
def create_plan(
    data: PlanCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PlanService(db, current_user).create(data)


@router.patch("/plans/{plan_id}", response_model=PlanResponse)
def update_plan(
    plan_id: int,
    data: PlanUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PlanService(db, current_user).update(plan_id, data)


@router.delete("/plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    PlanService(db, current_user).delete(plan_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/subscription", response_model=SubscriptionResponse)
def my_subscription(
    church_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The caller's church (or, for the owner, the selected church)."""
    return SubscriptionService(db, current_user).snapshot(church_id)


@router.put("/churches/{church_id}/plan", response_model=SubscriptionResponse)
def activate_plan(
    church_id: int,
    data: ActivatePlanRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Pin a package on a church and compute its expiry automatically."""
    return SubscriptionService(db, current_user).activate(church_id, data)


@router.put("/churches/{church_id}/expiry", response_model=SubscriptionResponse)
def set_expiry(
    church_id: int,
    expiry_date: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Manual expiry edit for the platform owner."""
    return SubscriptionService(db, current_user).set_expiry(church_id, expiry_date)
