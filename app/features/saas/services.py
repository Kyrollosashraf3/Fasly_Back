"""Packages (plans), church subscriptions and the usage snapshot.

The platform owner creates a package: its features, its person cap, its price
and whether it is billed monthly or yearly. Monthly and yearly are two rows,
so each carries its own id. The owner then pins one package id on a church
(``churches.plan_id``); the expiry date is derived from the activation date
and the package period, and can always be edited by hand afterwards.
"""

from __future__ import annotations

import re
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import func

from app.core.data.base import BaseService
from app.core.data.common import commit, deny, ensure_unique, get_or_404
from app.features.church.models.church import Church
from app.features.person.models.person import Person
from app.features.saas.catalog import FEATURE_LABELS, FEATURE_KEYS, FEATURE_NOTES
from app.features.saas.models.plan import Plan
from app.features.saas.schemas.plan import (
    ActivatePlanRequest,
    PlanCreate,
    PlanUpdate,
)
from app.models.enums import RoleEnum

#: Days before the expiry date that count as "renew it now".
EXPIRY_WARNING_DAYS = 7


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or f"plan-{date.today().isoformat()}"


def _persons_count(db, church_id: int) -> int:
    return int(
        db.query(func.count(Person.id))
        .filter(Person.church_id == church_id)
        .scalar()
        or 0
    )


def _plan_dict(plan: Plan | None) -> dict | None:
    if plan is None:
        return None
    return {
        "id": plan.id,
        "name": plan.name,
        "code": plan.code,
        "billing_period": plan.billing_period,
        "price": float(plan.price or 0),
        "max_persons": plan.max_persons,
        "features": list(plan.features or []),
        "description": plan.description,
        "is_active": bool(plan.is_active),
        "period_label": plan.period_label,
        "duration_months": plan.duration_months,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
    }


def subscription_for_church(db, church: Church | None) -> dict | None:
    """The full subscription picture of one church, safe to serialize.

    Used by ``/saas/subscription`` and by ``/auth/me`` for the sign-in note.
    """
    if church is None:
        return None

    plan = db.get(Plan, church.plan_id) if church.plan_id else None
    persons_count = _persons_count(db, church.id)
    max_persons = plan.max_persons if plan is not None else None
    persons_remaining = (
        max(0, max_persons - persons_count) if max_persons is not None else None
    )

    today = date.today()
    days_left = (
        (church.expiry_date - today).days if church.expiry_date is not None else None
    )

    if plan is None:
        plan_status = "none"
    elif not church.is_active:
        plan_status = "suspended"
    elif church.expiry_date is None:
        plan_status = "active"
    elif days_left is not None and days_left < 0:
        plan_status = "expired"
    elif days_left is not None and days_left <= EXPIRY_WARNING_DAYS:
        plan_status = "expiring"
    else:
        plan_status = "active"

    plan_features = set(plan.features or []) if plan is not None else set(FEATURE_KEYS)
    features = [
        {
            "key": key,
            "label": FEATURE_LABELS[key],
            "note": FEATURE_NOTES[key],
            "enabled": key in plan_features,
        }
        for key in FEATURE_KEYS
    ]

    return {
        "church_id": church.id,
        "church_name": church.name,
        "status": plan_status,
        "is_active": bool(church.is_active),
        "expiry_date": church.expiry_date.isoformat() if church.expiry_date else None,
        "started_on": (
            church.plan_started_at.isoformat() if church.plan_started_at else None
        ),
        "days_left": days_left,
        "plan": _plan_dict(plan),
        "persons_count": persons_count,
        "persons_remaining": persons_remaining,
        "features": features,
        "note": _note_for(plan_status, church, plan, days_left, persons_count),
    }


def _note_for(
    plan_status: str,
    church: Church,
    plan: Plan | None,
    days_left: int | None,
    persons_count: int,
) -> str | None:
    """The Arabic line the app shows on the sign-in screen / banner."""
    if plan is None:
        return (
            "الكنيسة لسه مش مشتركة في أي باقة. اختار باقة من صفحة الاشتراكات "
            "عشان المميزات تتفعل."
        )
    if plan_status == "suspended":
        return "اشتراك الكنيسة موقوف مؤقتًا. كلّم إدارة المنصة لإعادة تفعيله."
    if plan_status == "expired":
        expiry = church.expiry_date.isoformat() if church.expiry_date else ""
        return (
            f"اشتراك الكنيسة خلص بتاريخ {expiry}. جدد الاشتراك عشان المميزات "
            "ترجع زي ما كانت."
        )
    if plan_status == "expiring":
        return (
            f"فاضل {days_left} يوم على انتهاء اشتراك «{plan.name}». "
            "جدد الاشتراك قبل ما المميزات تتوقف."
        )
    if plan.max_persons is not None and persons_count >= plan.max_persons:
        return (
            f"الكنيسة وصلت الحد الأقصى لعدد الأشخاص في الباقة "
            f"({persons_count}/{plan.max_persons}). رقّي الباقة عشان تضيف غيرهم."
        )
    return None


class PlanService(BaseService):
    """Packages: the platform owner writes, every login may read them."""

    def is_owner(self) -> bool:
        return self.user.role == RoleEnum.SUPER_ADMIN

    def _ensure_owner(self) -> None:
        if not self.is_owner():
            deny("Only the platform owner can manage subscription plans.")

    def list(self, *, active_only: bool = False) -> list[Plan]:
        query = self.db.query(Plan)
        if active_only or not self.is_owner():
            query = query.filter(Plan.is_active.is_(True))
        return query.order_by(Plan.billing_period, Plan.price, Plan.id).all()

    def get(self, plan_id: int) -> Plan:
        return get_or_404(self.db, Plan, plan_id, "Plan")

    def create(self, data: PlanCreate) -> Plan:
        self._ensure_owner()
        name = " ".join(data.name.split())
        ensure_unique(self.db, Plan, "name", name, label="Plan")
        code = data.code or _slug(f"{name}-{data.billing_period}")
        ensure_unique(self.db, Plan, "code", code, label="Plan code")
        plan = Plan(
            name=name,
            code=code,
            billing_period=data.billing_period,
            price=float(data.price or 0),
            max_persons=data.max_persons,
            features=list(data.features or []),
            description=data.description,
            is_active=data.is_active,
        )
        self.db.add(plan)
        commit(self.db, f"Plan create name={name} period={data.billing_period}")
        return plan

    def update(self, plan_id: int, data: PlanUpdate) -> Plan:
        self._ensure_owner()
        plan = self.get(plan_id)
        fields = data.model_fields_set
        if "name" in fields and data.name is not None:
            name = " ".join(data.name.split())
            ensure_unique(
                self.db, Plan, "name", name, exclude_id=plan_id, label="Plan"
            )
            plan.name = name
        if "code" in fields and data.code is not None:
            ensure_unique(
                self.db, Plan, "code", data.code, exclude_id=plan_id,
                label="Plan code",
            )
            plan.code = data.code
        for field in (
            "billing_period",
            "price",
            "max_persons",
            "features",
            "description",
            "is_active",
        ):
            if field in fields:
                value = getattr(data, field)
                if field == "price" and value is not None:
                    value = float(value)
                setattr(plan, field, value)
        commit(self.db, f"Plan update id={plan_id}")
        return plan

    def delete(self, plan_id: int) -> None:
        self._ensure_owner()
        plan = self.get(plan_id)
        used = (
            self.db.query(Church.id).filter(Church.plan_id == plan_id).first()
            is not None
        )
        if used:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Some churches are subscribed to this plan. Move them to "
                    "another plan, or deactivate it instead."
                ),
            )
        self.db.delete(plan)
        commit(self.db, f"Plan delete id={plan_id}")


class SubscriptionService(BaseService):
    """Read one church's subscription; the owner also activates a plan."""

    def _church(self, church_id: int | None) -> Church:
        if self.user.role == RoleEnum.SUPER_ADMIN:
            target = church_id or getattr(self.user, "selected_church_id", None)
            if target is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Choose a church (church_id) to see its subscription.",
                )
            return get_or_404(self.db, Church, int(target), "Church")
        if self.user.church_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="This account is not linked to a church.",
            )
        return get_or_404(self.db, Church, self.user.church_id, "Church")

    def snapshot(self, church_id: int | None = None) -> dict:
        return subscription_for_church(self.db, self._church(church_id))

    def activate(self, church_id: int, data: ActivatePlanRequest) -> dict:
        if self.user.role != RoleEnum.SUPER_ADMIN:
            deny("Only the platform owner can activate a plan.")
        church = get_or_404(self.db, Church, church_id, "Church")
        plan = get_or_404(self.db, Plan, data.plan_id, "Plan")
        started = data.started_on or date.today()
        expiry = data.expiry_date or plan.expiry_after(started)
        church.plan_id = plan.id
        church.plan_started_at = started
        church.expiry_date = expiry
        commit(
            self.db,
            f"Church {church_id} plan={plan.id} expiry={expiry.isoformat()}",
        )
        return subscription_for_church(self.db, church)

    def set_expiry(self, church_id: int, expiry: date | None) -> dict:
        """Manual expiry edit - overrides whatever the plan computed."""
        if self.user.role != RoleEnum.SUPER_ADMIN:
            deny("Only the platform owner can change the expiry date.")
        church = get_or_404(self.db, Church, church_id, "Church")
        church.expiry_date = expiry
        commit(self.db, f"Church {church_id} expiry={expiry}")
        return subscription_for_church(self.db, church)
