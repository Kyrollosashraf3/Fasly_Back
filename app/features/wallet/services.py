"""خدمات الطايو: محفظة الولد، إرسال وخصم، حد الفصل، وطايو الفرق."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, func
from sqlalchemy.orm import Query, Session, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    commit,
    deny,
    effective_role_enums,
    ensure_boy_access,
    ensure_my_church,
    ensure_my_class,
    ensure_staff,
    get_or_404,
    has_role,
    is_unrestricted,
    my_class_ids,
    scope_church,
    user_active_assignments,
)
from app.models.enums import RoleEnum, SubscriptionTypeEnum
from app.features.attendance.models.attend import Attend
from app.features.person.models.person import Person
from app.features.person.schemas.person import PersonUpdate
from app.features.person.services import PersonService
from app.features.promotion.services import ensure_current_service_year
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.subscription.models.subscription import Subscription
from app.features.task.models.task import Task
from app.features.task_value.models.task_value import TaskValue
from app.features.team.models.team import Team
from app.features.team.models.team_assignment import TeamAssignment
from app.features.trip.models.trip import Trip
from app.features.trip.models.trip_assignment import TripAssignment
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.wallet.models import (
    BoyWallet,
    ClassTokenBudget,
    TeamTokenEntry,
    WalletTransaction,
)
from app.features.wallet.schemas import (
    BoyProfileUpdate,
    BoyTokenAdjust,
    BoyTokenSend,
    BudgetSet,
    TeamTokenAdjust,
    TeamTokenSend,
)


# --------------------------------------------------------------- helpers


def get_or_create_wallet(db: Session, church_id: int, person_id: int) -> BoyWallet:
    wallet = (
        db.query(BoyWallet)
        .filter(BoyWallet.church_id == church_id, BoyWallet.person_id == person_id)
        .first()
    )
    if wallet is None:
        wallet = BoyWallet(church_id=church_id, person_id=person_id, balance=0)
        db.add(wallet)
        db.flush()
    return wallet


def wallet_credit(
    db: Session,
    *,
    church_id: int,
    person_id: int,
    amount: int,
    kind: str,
    class_id: int | None = None,
    service_year_id: int | None = None,
    budget_id: int | None = None,
    ref_type: str | None = None,
    ref_id: int | None = None,
    note: str | None = None,
    created_by: int | None = None,
) -> WalletTransaction | None:
    """Add tokens to a boy's wallet and record the ledger line (no commit)."""
    if amount <= 0:
        return None
    wallet = get_or_create_wallet(db, church_id, person_id)
    wallet.balance = (wallet.balance or 0) + amount
    tx = WalletTransaction(
        church_id=church_id,
        wallet_id=wallet.id,
        person_id=person_id,
        class_id=class_id,
        service_year_id=service_year_id,
        budget_id=budget_id,
        amount=amount,
        kind=kind,
        ref_type=ref_type,
        ref_id=ref_id,
        note=note,
        created_by=created_by,
    )
    db.add(tx)
    db.flush()
    return tx


def wallet_debit(
    db: Session,
    *,
    church_id: int,
    person_id: int,
    amount: int,
    kind: str,
    class_id: int | None = None,
    service_year_id: int | None = None,
    budget_id: int | None = None,
    ref_type: str | None = None,
    ref_id: int | None = None,
    note: str | None = None,
    created_by: int | None = None,
    allow_negative: bool = False,
) -> WalletTransaction | None:
    """Take tokens from a boy's wallet (no commit). Raises 400 if too low."""
    if amount <= 0:
        return None
    wallet = get_or_create_wallet(db, church_id, person_id)
    balance = wallet.balance or 0
    if not allow_negative and balance < amount:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"رصيد المحفظة لا يكفي. المتاح {balance} طايو والمطلوب {amount}.",
        )
    wallet.balance = balance - amount
    tx = WalletTransaction(
        church_id=church_id,
        wallet_id=wallet.id,
        person_id=person_id,
        class_id=class_id,
        service_year_id=service_year_id,
        budget_id=budget_id,
        amount=-amount,
        kind=kind,
        ref_type=ref_type,
        ref_id=ref_id,
        note=note,
        created_by=created_by,
    )
    db.add(tx)
    db.flush()
    return tx


def _get_budget(
    db: Session, church_id: int, class_id: int, service_year_id: int
) -> ClassTokenBudget | None:
    return (
        db.query(ClassTokenBudget)
        .filter(
            ClassTokenBudget.church_id == church_id,
            ClassTokenBudget.class_id == class_id,
            ClassTokenBudget.service_year_id == service_year_id,
        )
        .first()
    )


def _budget_used(db: Session, budget_id: int) -> int:
    boy_used = (
        db.query(func.coalesce(func.sum(WalletTransaction.amount), 0))
        .filter(WalletTransaction.budget_id == budget_id)
        .scalar()
        or 0
    )
    team_used = (
        db.query(func.coalesce(func.sum(TeamTokenEntry.amount), 0))
        .filter(TeamTokenEntry.budget_id == budget_id)
        .scalar()
        or 0
    )
    return int(boy_used) + int(team_used)


def _team_balance(db: Session, team_id: int, service_year_id: int) -> int:
    total = (
        db.query(func.coalesce(func.sum(TeamTokenEntry.amount), 0))
        .filter(
            TeamTokenEntry.team_id == team_id,
            TeamTokenEntry.service_year_id == service_year_id,
        )
        .scalar()
        or 0
    )
    return int(total)


def _consume_budget(
    db: Session,
    *,
    user,
    church_id: int,
    class_id: int,
    service_year_id: int,
    amount: int,
) -> int | None:
    """Check the class yearly limit, return the budget id the spend draws from."""
    budget = _get_budget(db, church_id, class_id, service_year_id)
    if budget is None:
        # Every login (even the super admin) spends from the class balance
        # set by the stage amin; no balance means no send/charge.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="لا يوجد رصيد طايو لهذا الفصل في السنة الحالية. أمين المرحلة يحدده أولًا.",
        )
    used = _budget_used(db, budget.id)
    remaining = budget.limit_amount - used
    if amount > remaining:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"الحد المتبقي للفصل {remaining} طايو فقط، والمطلوب {amount}.",
        )
    return budget.id


def _tx_dict(tx: WalletTransaction) -> dict:
    return {
        "id": tx.id,
        "amount": tx.amount,
        "kind": tx.kind,
        "note": tx.note,
        "class_id": tx.class_id,
        "ref_type": tx.ref_type,
        "ref_id": tx.ref_id,
        "created_at": tx.created_at,
        "created_by": tx.created_by,
        "created_by_name": _creator_name(tx.creator),
    }


def _creator_name(creator) -> str | None:
    if creator is None:
        return None
    return creator.display_name or creator.phone


def _budget_dict(db: Session, budget: ClassTokenBudget) -> dict:
    class_name = None
    klass = db.get(SchoolClass, budget.class_id)
    if klass is not None:
        class_name = klass.name
    used = _budget_used(db, budget.id)
    return {
        "id": budget.id,
        "class_id": budget.class_id,
        "class_name": class_name,
        "service_year_id": budget.service_year_id,
        "service_year_name": None,
        "limit_amount": budget.limit_amount,
        "used": used,
        "remaining": budget.limit_amount - used,
    }


# ------------------------------------------------------------ staff service


class WalletService(BaseService):
    """إرسال/خصم طايو للأولاد والفرق، وضبط حد الفصل السنوي."""

    # ------------------------------------------------------------- budgets
    def list_budgets(self, class_id: int | None = None) -> list[dict]:
        ensure_staff(self.user)
        if class_id is not None:
            self.ensure_class(class_id)
            class_ids = [class_id]
        else:
            mine = my_class_ids(self.db, self.user)
            if mine is None:
                query = scope_church(
                    self.db.query(SchoolClass.id), SchoolClass, self.user
                )
                class_ids = [row[0] for row in query.order_by(SchoolClass.id)]
            else:
                class_ids = mine
        rows: list[dict] = []
        for cid in class_ids:
            klass = self.db.get(SchoolClass, cid)
            if klass is None:
                continue
            year = ensure_current_service_year(self.db, klass.church_id)
            budget = _get_budget(self.db, klass.church_id, cid, year.id)
            if budget is None:
                rows.append(
                    {
                        "id": None,
                        "class_id": cid,
                        "class_name": klass.name,
                        "service_year_id": year.id,
                        "service_year_name": year.name,
                        "limit_amount": 0,
                        "used": 0,
                        "remaining": 0,
                    }
                )
            else:
                item = _budget_dict(self.db, budget)
                item["service_year_name"] = year.name
                rows.append(item)
        return rows

    def set_budget(self, data: BudgetSet) -> dict:
        if not has_role(
            self.user,
            RoleEnum.GENERAL_ADMIN,
            RoleEnum.ABONA,
            RoleEnum.SUPER_ADMIN,
        ):
            deny("تحديد حد الطايو متاح لأمين المرحلة أو أبونا أو الأدمن العام.")
        self.ensure_class(data.class_id)
        klass = get_or_404(self.db, SchoolClass, data.class_id, "Class")
        year = ensure_current_service_year(self.db, klass.church_id)
        budget = _get_budget(self.db, klass.church_id, data.class_id, year.id)
        if budget is None:
            budget = ClassTokenBudget(
                church_id=klass.church_id,
                class_id=data.class_id,
                service_year_id=year.id,
                limit_amount=data.limit_amount,
                created_by=self.user_id,
            )
            self.db.add(budget)
        else:
            budget.limit_amount = data.limit_amount
        commit(self.db, f"Class token budget set class={data.class_id}")
        item = _budget_dict(self.db, budget)
        item["service_year_name"] = year.name
        return item

    # -------------------------------------------------------------- lookup
    def _boy_assignment(self, assignment_id: int, *, require_active: bool = True):
        assignment = (
            self.db.query(UserAssignment)
            .options(
                joinedload(UserAssignment.person),
                joinedload(UserAssignment.role),
            )
            .filter(UserAssignment.id == assignment_id)
            .first()
        )
        if assignment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="الولد غير موجود.",
            )
        if assignment.role is None or assignment.role.name != "BOY":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="هذا التعيين ليس لولد.",
            )
        if require_active and not assignment.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="تعيين الولد غير نشط.",
            )
        return assignment

    def boy_wallet(self, assignment_id: int) -> dict:
        assignment = self._boy_assignment(assignment_id, require_active=False)
        ensure_boy_access(self.db, self.user, assignment)
        wallet = (
            self.db.query(BoyWallet)
            .filter(
                BoyWallet.church_id == assignment.church_id,
                BoyWallet.person_id == assignment.person_id,
            )
            .first()
        )
        txs = (
            self.db.query(WalletTransaction)
            .options(joinedload(WalletTransaction.creator))
            .filter(
                WalletTransaction.church_id == assignment.church_id,
                WalletTransaction.person_id == assignment.person_id,
            )
            .order_by(WalletTransaction.created_at.desc(), WalletTransaction.id.desc())
            .all()
        )
        return {
            "person_id": assignment.person_id,
            "boy_assignment_id": assignment.id,
            "boy_name": assignment.person.full_name
            if assignment.person is not None
            else "",
            "balance": int(wallet.balance) if wallet is not None else 0,
            "transactions": [_tx_dict(tx) for tx in txs],
        }

    # ---------------------------------------------------------------- sends
    def send_to_boy(self, data: BoyTokenSend) -> dict:
        ensure_staff(self.user)
        assignment = self._boy_assignment(data.boy_assignment_id)
        ensure_my_church(self.db, self.user, assignment.church_id)
        ensure_my_class(self.db, self.user, assignment.class_id)
        year = ensure_current_service_year(self.db, assignment.church_id)
        budget_id = _consume_budget(
            self.db,
            user=self.user,
            church_id=assignment.church_id,
            class_id=assignment.class_id,
            service_year_id=year.id,
            amount=data.amount,
        )
        wallet_credit(
            self.db,
            church_id=assignment.church_id,
            person_id=assignment.person_id,
            amount=data.amount,
            kind="send",
            class_id=assignment.class_id,
            service_year_id=year.id,
            budget_id=budget_id,
            note=(data.note or "").strip() or "تحويل طايو من الخادم",
            created_by=self.user_id,
        )
        commit(self.db, f"Wallet send boy={assignment.id} amount={data.amount}")
        return self.boy_wallet(assignment.id)

    def adjust_boy(self, data: BoyTokenAdjust) -> dict:
        ensure_staff(self.user)
        assignment = self._boy_assignment(data.boy_assignment_id)
        ensure_my_church(self.db, self.user, assignment.church_id)
        ensure_my_class(self.db, self.user, assignment.class_id)
        year = ensure_current_service_year(self.db, assignment.church_id)
        note = (data.note or "").strip() or (
            "شحن يدوي" if data.direction == "charge" else "خصم يدوي"
        )
        if data.direction == "charge":
            # Charging a boy draws from the class yearly balance.
            budget_id = _consume_budget(
                self.db,
                user=self.user,
                church_id=assignment.church_id,
                class_id=assignment.class_id,
                service_year_id=year.id,
                amount=data.amount,
            )
            wallet_credit(
                self.db,
                church_id=assignment.church_id,
                person_id=assignment.person_id,
                amount=data.amount,
                kind="charge",
                class_id=assignment.class_id,
                service_year_id=year.id,
                budget_id=budget_id,
                note=note,
                created_by=self.user_id,
            )
        else:
            # Deducting a boy returns the tokens to the class balance.
            budget = _get_budget(self.db, assignment.church_id, assignment.class_id, year.id)
            wallet_debit(
                self.db,
                church_id=assignment.church_id,
                person_id=assignment.person_id,
                amount=data.amount,
                kind="deduct",
                class_id=assignment.class_id,
                service_year_id=year.id,
                budget_id=budget.id if budget is not None else None,
                note=note,
                created_by=self.user_id,
            )
        commit(self.db, f"Wallet adjust boy={assignment.id} dir={data.direction}")
        return self.boy_wallet(assignment.id)

    # ---------------------------------------------------------------- teams
    def _team(self, team_id: int) -> Team:
        team = get_or_404(self.db, Team, team_id, "Team")
        ensure_my_church(self.db, self.user, team.church_id)
        ensure_my_class(self.db, self.user, team.class_id)
        return team

    def send_to_team(self, data: TeamTokenSend) -> list[dict]:
        ensure_staff(self.user)
        team = self._team(data.team_id)
        year = ensure_current_service_year(self.db, team.church_id)
        budget_id = _consume_budget(
            self.db,
            user=self.user,
            church_id=team.church_id,
            class_id=team.class_id,
            service_year_id=year.id,
            amount=data.amount,
        )
        self.db.add(
            TeamTokenEntry(
                church_id=team.church_id,
                class_id=team.class_id,
                team_id=team.id,
                service_year_id=year.id,
                budget_id=budget_id,
                amount=data.amount,
                kind="award",
                note=(data.note or "").strip() or "تحويل طايو للفريق",
                created_by=self.user_id,
            )
        )
        commit(self.db, f"Team tokens send team={team.id} amount={data.amount}")
        return self.team_standings(team.class_id)

    def adjust_team(self, data: TeamTokenAdjust) -> list[dict]:
        ensure_staff(self.user)
        team = self._team(data.team_id)
        year = ensure_current_service_year(self.db, team.church_id)
        budget = _get_budget(self.db, team.church_id, team.class_id, year.id)
        if data.direction == "deduct":
            balance = _team_balance(self.db, team.id, year.id)
            if balance < data.amount:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"رصيد الفريق {balance} طايو فقط، والمطلوب خصم {data.amount}.",
                )
            amount = -data.amount
            kind = "deduct"
            budget_id = budget.id if budget is not None else None
        else:
            amount = data.amount
            kind = "charge"
            budget_id = _consume_budget(
                self.db,
                user=self.user,
                church_id=team.church_id,
                class_id=team.class_id,
                service_year_id=year.id,
                amount=data.amount,
            )
        self.db.add(
            TeamTokenEntry(
                church_id=team.church_id,
                class_id=team.class_id,
                team_id=team.id,
                service_year_id=year.id,
                budget_id=budget_id,
                amount=amount,
                kind=kind,
                note=(data.note or "").strip()
                or ("شحن طايو للفريق" if amount > 0 else "خصم طايو من الفريق"),
                created_by=self.user_id,
            )
        )
        commit(self.db, f"Team tokens adjust team={team.id} dir={data.direction}")
        return self.team_standings(team.class_id)

    def team_standings(self, class_id: int) -> list[dict]:
        self.ensure_class(class_id)
        klass = get_or_404(self.db, SchoolClass, class_id, "Class")
        year = ensure_current_service_year(self.db, klass.church_id)
        teams = (
            self.db.query(Team)
            .filter(Team.church_id == klass.church_id, Team.class_id == class_id)
            .order_by(Team.team_name, Team.id)
            .all()
        )
        rows: list[dict] = []
        for team in teams:
            entries = (
                self.db.query(TeamTokenEntry)
                .filter(
                    TeamTokenEntry.team_id == team.id,
                    TeamTokenEntry.service_year_id == year.id,
                )
                .all()
            )
            received = sum(entry.amount for entry in entries if entry.amount > 0)
            deducted = sum(-entry.amount for entry in entries if entry.amount < 0)
            rows.append(
                {
                    "team_id": team.id,
                    "team_name": team.team_name,
                    "class_id": team.class_id,
                    "balance": received - deducted,
                    "total_received": received,
                    "total_deducted": deducted,
                }
            )
        rows.sort(key=lambda row: (-row["total_received"], row["team_name"]))
        return rows

    def team_entries(self, team_id: int) -> list[dict]:
        team = self._team(team_id)
        year = ensure_current_service_year(self.db, team.church_id)
        entries = (
            self.db.query(TeamTokenEntry)
            .options(joinedload(TeamTokenEntry.creator))
            .filter(
                TeamTokenEntry.team_id == team.id,
                TeamTokenEntry.service_year_id == year.id,
            )
            .order_by(TeamTokenEntry.created_at.desc(), TeamTokenEntry.id.desc())
            .all()
        )
        return [
            {
                "id": entry.id,
                "team_id": entry.team_id,
                "amount": entry.amount,
                "kind": entry.kind,
                "note": entry.note,
                "service_year_id": entry.service_year_id,
                "created_at": entry.created_at,
                "created_by": entry.created_by,
                "created_by_name": _creator_name(entry.creator),
            }
            for entry in entries
        ]


# -------------------------------------------------------------- boy account


class BoyAccountService(BaseService):
    """حساب الولد (BOY assignment): محفظته، رحلاته، مسابقاته، وحضوره."""

    def _context(self) -> tuple[UserAssignment, Person]:
        ensure_my_church(self.db, self.user, self.user.church_id)
        assignments = user_active_assignments(
            self.db, self.user, role_names=("BOY",)
        )
        if not assignments:
            deny("هذا الحساب ليس حساب ولد.")
        assignment = assignments[0]
        person = self.db.get(Person, assignment.person_id)
        if person is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="بيانات الولد غير موجودة.",
            )
        return assignment, person

    def _wallet_summary(self, assignment: UserAssignment, person: Person) -> dict:
        wallet = (
            self.db.query(BoyWallet)
            .filter(
                BoyWallet.church_id == assignment.church_id,
                BoyWallet.person_id == person.id,
            )
            .first()
        )
        txs = (
            self.db.query(WalletTransaction)
            .options(joinedload(WalletTransaction.creator))
            .filter(
                WalletTransaction.church_id == assignment.church_id,
                WalletTransaction.person_id == person.id,
            )
            .order_by(WalletTransaction.created_at.desc(), WalletTransaction.id.desc())
            .limit(50)
            .all()
        )
        return {
            "balance": int(wallet.balance) if wallet is not None else 0,
            "transactions": [_tx_dict(tx) for tx in txs],
        }

    def _attendance_summary(self, assignment: UserAssignment) -> dict:
        klass = self.db.get(SchoolClass, assignment.class_id)
        church_id = klass.church_id if klass is not None else assignment.church_id
        year = ensure_current_service_year(self.db, church_id)
        start, end = year.starts_on, year.ends_on
        total = (
            self.db.query(func.count(func.distinct(Attend.date)))
            .filter(
                Attend.church_id == assignment.church_id,
                Attend.class_id == assignment.class_id,
                Attend.date >= start,
                Attend.date <= end,
            )
            .scalar()
            or 0
        )
        present = (
            self.db.query(func.count(Attend.id))
            .filter(
                Attend.church_id == assignment.church_id,
                Attend.user_assignment_id == assignment.id,
                Attend.present.is_(True),
                Attend.date >= start,
                Attend.date <= end,
            )
            .scalar()
            or 0
        )
        liturgy = (
            self.db.query(func.count(Attend.id))
            .filter(
                Attend.church_id == assignment.church_id,
                Attend.user_assignment_id == assignment.id,
                Attend.liturgy.is_(True),
                Attend.date >= start,
                Attend.date <= end,
            )
            .scalar()
            or 0
        )
        total = int(total)
        present = int(present)
        liturgy = int(liturgy)
        return {
            "total_sessions": total,
            "present": present,
            "liturgy": liturgy,
            "attendance_percent": round(present * 100 / total) if total else 0,
            "liturgy_percent": round(liturgy * 100 / total) if total else 0,
        }

    def _available_trips(
        self, assignment: UserAssignment, wallet_balance: int
    ) -> list[dict]:
        trips = (
            self.db.query(Trip)
            .filter(
                Trip.church_id == assignment.church_id,
                Trip.status == "active",
                Trip.assignments.any(
                    and_(
                        TripAssignment.class_id == assignment.class_id,
                        TripAssignment.target_type == "boy",
                    )
                ),
            )
            .order_by(Trip.created_at.desc(), Trip.id.desc())
            .all()
        )
        rows: list[dict] = []
        for trip in trips:
            subs = (
                self.db.query(Subscription)
                .filter(
                    Subscription.trip_id == trip.id,
                    Subscription.boy_assignment_id == assignment.id,
                )
                .all()
            )
            charged = [s for s in subs if s.type.value == "charge"]
            paid_money = sum(
                s.value
                for s in subs
                if s.type.value == "charge" and (s.payment_type or "money") == "money"
            ) - sum(
                s.value
                for s in subs
                if s.type.value == "recover" and (s.payment_type or "money") == "money"
            )
            paid_tokens = sum(
                s.value
                for s in subs
                if s.type.value == "charge" and s.payment_type == "tokens"
            )
            registered = bool(charged)
            remaining = max(0, trip.cost - paid_money - paid_tokens)
            rows.append(
                {
                    "id": trip.id,
                    "name": trip.name,
                    "cost": trip.cost,
                    "created_at": trip.created_at,
                    "registered": registered,
                    "paid_money": paid_money,
                    "paid_tokens": paid_tokens,
                    "remaining": remaining,
                    "can_pay_tokens": (
                        not registered
                        and trip.cost <= wallet_balance
                    ),
                }
            )
        return rows

    def _pending_tasks(self, assignment: UserAssignment) -> list[dict]:
        done_ids = [
            row[0]
            for row in self.db.query(TaskValue.task_id)
            .filter(TaskValue.boy_assignment_id == assignment.id)
            .all()
        ]
        query = self.db.query(Task).filter(
            Task.church_id == assignment.church_id,
            Task.class_id == assignment.class_id,
            Task.status == "active",
        )
        if done_ids:
            query = query.filter(~Task.id.in_(done_ids))
        tasks = query.order_by(Task.created_at.desc(), Task.id.desc()).all()
        return [
            {
                "id": task.id,
                "task_name": task.task_name,
                "value": task.value,
                "created_at": task.created_at,
            }
            for task in tasks
        ]

    def _done_tasks(self, assignment: UserAssignment) -> list[dict]:
        """Competitions this boy already recited (recorded in task_values)."""
        rows = (
            self.db.query(TaskValue)
            .options(joinedload(TaskValue.task))
            .filter(TaskValue.boy_assignment_id == assignment.id)
            .order_by(TaskValue.action_date.desc(), TaskValue.id.desc())
            .all()
        )
        return [
            {
                "id": row.task_id,
                "task_id": row.task_id,
                "task_name": row.task.task_name if row.task else None,
                "value": int(row.task.value) if row.task else 0,
                "date": row.action_date.isoformat() if row.action_date else None,
                "received": bool(row.received),
            }
            for row in rows
        ]

    def overview(self) -> dict:
        assignment, person = self._context()
        klass = self.db.get(SchoolClass, assignment.class_id)
        wallet = self._wallet_summary(assignment, person)
        team_rows = (
            self.team_standings_for_church(assignment.church_id, assignment.class_id)
        )
        return {
            "person_id": person.id,
            "boy_assignment_id": assignment.id,
            "full_name": person.full_name,
            "phone": person.phone,
            "phone_2": person.phone_2,
            "birth_date": person.birth_date,
            "zone": person.zone,
            "address": person.address,
            "note": person.note,
            "class_id": assignment.class_id,
            "class_name": klass.name if klass is not None else None,
            "wallet": wallet,
            "attendance": self._attendance_summary(assignment),
            "trips": self._available_trips(assignment, wallet["balance"]),
            "pending_tasks": self._pending_tasks(assignment),
            "done_tasks": self._done_tasks(assignment),
            "team_standings": team_rows,
        }

    def team_standings_for_church(
        self, church_id: int, class_id: int
    ) -> list[dict]:
        """ترتيب فرق الفصل في السنة الحالية (للعرض في حساب الولد)."""
        year = ensure_current_service_year(self.db, church_id)
        teams = (
            self.db.query(Team)
            .filter(Team.church_id == church_id, Team.class_id == class_id)
            .order_by(Team.team_name, Team.id)
            .all()
        )
        rows: list[dict] = []
        for team in teams:
            entries = (
                self.db.query(TeamTokenEntry)
                .filter(
                    TeamTokenEntry.team_id == team.id,
                    TeamTokenEntry.service_year_id == year.id,
                )
                .all()
            )
            received = sum(entry.amount for entry in entries if entry.amount > 0)
            deducted = sum(-entry.amount for entry in entries if entry.amount < 0)
            rows.append(
                {
                    "team_id": team.id,
                    "team_name": team.team_name,
                    "class_id": team.class_id,
                    "balance": received - deducted,
                    "total_received": received,
                    "total_deducted": deducted,
                }
            )
        rows.sort(key=lambda row: (-row["total_received"], row["team_name"]))
        return rows

    def pay_trip_with_tokens(self, trip_id: int) -> dict:
        assignment, person = self._context()
        trip = get_or_404(self.db, Trip, trip_id, "Trip")
        if trip.church_id != assignment.church_id:
            deny("هذه الرحلة ليست في كنيستك.")
        if trip.status != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="هذه الرحلة غير متاحة للحجز.",
            )
        targeted = (
            self.db.query(TripAssignment.id)
            .filter(
                TripAssignment.trip_id == trip.id,
                TripAssignment.class_id == assignment.class_id,
                TripAssignment.target_type == "boy",
            )
            .first()
        )
        if targeted is None:
            deny("هذه الرحلة غير متاحة لفصلك.")
        already = (
            self.db.query(Subscription.id)
            .filter(
                Subscription.trip_id == trip.id,
                Subscription.boy_assignment_id == assignment.id,
                Subscription.type == "charge",
            )
            .first()
        )
        if already is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="أنت محجوز في هذه الرحلة بالفعل.",
            )
        cost = int(trip.cost or 0)
        wallet = (
            self.db.query(BoyWallet)
            .filter(
                BoyWallet.church_id == assignment.church_id,
                BoyWallet.person_id == person.id,
            )
            .first()
        )
        balance = int(wallet.balance) if wallet is not None else 0
        if cost > balance:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"رصيدك {balance} طايو، وتكلفة الرحلة {cost} طايو.",
            )
        year = ensure_current_service_year(self.db, assignment.church_id)
        sub = Subscription(
            church_id=assignment.church_id,
            boy_assignment_id=assignment.id,
            teacher_assignment_id=None,
            trip_id=trip.id,
            type=SubscriptionTypeEnum.CHARGE,
            payment_type="tokens",
            value=cost,
            note="دفع بالطايو من حساب الولد",
            date=date.today(),
            created_by=self.user_id,
        )
        self.db.add(sub)
        self.db.flush()
        if cost > 0:
            wallet_debit(
                self.db,
                church_id=assignment.church_id,
                person_id=person.id,
                amount=cost,
                kind="trip_payment",
                class_id=assignment.class_id,
                service_year_id=year.id,
                ref_type="subscription",
                ref_id=sub.id,
                note=f"حجز رحلة: {trip.name}",
                created_by=self.user_id,
            )
        commit(self.db, f"Boy pays trip={trip.id} with tokens")
        return {
            "id": sub.id,
            "trip_id": trip.id,
            "trip_name": trip.name,
            "value": cost,
            "payment_type": "tokens",
            "remaining_balance": max(0, balance - cost),
        }

    def update_profile(self, data: BoyProfileUpdate) -> dict:
        assignment, person = self._context()
        payload = data.model_dump(exclude_unset=True)
        extra = set(payload) - {"note"}
        if extra:
            deny("يمكنك كتابة ملاحظتك فقط. باقي البيانات يعدلها أمين الفصل.")
        if "note" in payload:
            PersonService(self.db, self.user).update(
                person.id, PersonUpdate(note=payload["note"])
            )
            self.db.refresh(person)
        return {
            "person_id": person.id,
            "full_name": person.full_name,
            "phone": person.phone,
            "phone_2": person.phone_2,
            "birth_date": person.birth_date,
            "zone": person.zone,
            "address": person.address,
            "note": person.note,
        }
