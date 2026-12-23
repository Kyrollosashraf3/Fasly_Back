"""مسارات الطايو: المحافظ، حد الفصل، طايو الفرق، وحساب الولد."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.user.models.user import User
from app.features.wallet.schemas import (
    BoyProfileUpdate,
    BoyTokenAdjust,
    BoyTokenSend,
    BudgetResponse,
    BudgetSet,
    BoyWalletResponse,
    TeamStanding,
    TeamTokenAdjust,
    TeamTokenEntryResponse,
    TeamTokenSend,
)
from app.features.wallet.services import BoyAccountService, WalletService

router = APIRouter(prefix="/wallet", tags=["Wallet"])
boy_router = APIRouter(prefix="/boy", tags=["Boy account"])


# ---------------------------------------------------------------- budgets
@router.get("/budgets", response_model=list[BudgetResponse])
def list_budgets(
    class_id: int | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).list_budgets(class_id=class_id)


@router.put("/budgets", response_model=BudgetResponse)
def set_budget(
    data: BudgetSet,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).set_budget(data)


# ------------------------------------------------------------------- boys
@router.get("/boys/{assignment_id}", response_model=BoyWalletResponse)
def get_boy_wallet(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).boy_wallet(assignment_id)


@router.post("/send", response_model=BoyWalletResponse)
def send_tokens_to_boy(
    data: BoyTokenSend,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).send_to_boy(data)


@router.post("/adjust", response_model=BoyWalletResponse)
def adjust_boy_tokens(
    data: BoyTokenAdjust,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).adjust_boy(data)


# ------------------------------------------------------------------ teams
@router.get("/teams/standings", response_model=list[TeamStanding])
def team_standings(
    class_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).team_standings(class_id)


@router.post("/teams/send", response_model=list[TeamStanding])
def send_tokens_to_team(
    data: TeamTokenSend,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).send_to_team(data)


@router.post("/teams/adjust", response_model=list[TeamStanding])
def adjust_team_tokens(
    data: TeamTokenAdjust,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).adjust_team(data)


@router.get("/teams/{team_id}/entries", response_model=list[TeamTokenEntryResponse])
def team_entries(
    team_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WalletService(db, current_user).team_entries(team_id)


# ------------------------------------------------------------- boy account
@boy_router.get("/me/overview")
def boy_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BoyAccountService(db, current_user).overview()


@boy_router.post("/me/trips/{trip_id}/pay-tokens")
def boy_pay_trip(
    trip_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BoyAccountService(db, current_user).pay_trip_with_tokens(trip_id)


@boy_router.patch("/me/profile")
def boy_update_profile(
    data: BoyProfileUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BoyAccountService(db, current_user).update_profile(data)
