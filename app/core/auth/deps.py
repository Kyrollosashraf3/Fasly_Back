"""Who is calling - resolved once per request and handed to every service."""

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session, joinedload

from app.config.logger import get_logger
from app.core.auth.security import decode_access_token
from app.core.data.common import MANAGERS, ensure_roles
from app.db.database import get_db
from app.features.person.models.person import Person
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum

logger = get_logger(__name__)

reusable_oauth2 = OAuth2PasswordBearer(tokenUrl="/auth/login")

_401 = {
    "detail": "Could not validate credentials",
    "headers": {"WWW-Authenticate": "Bearer"},
}


def _requested_church_id(request: Request) -> int | None:
    """The tenant the UI is currently looking at (?church_id= or x-church-id)."""
    raw = request.query_params.get("church_id") or request.headers.get("x-church-id")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="church_id must be an integer.",
        ) from None


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    token: str = Depends(reusable_oauth2),
) -> User:
    """Resolve the live User, its Person, and its active UserAssignments."""
    try:
        user_id = decode_access_token(token).get("sub")
    except jwt.PyJWTError:
        logger.warning("Invalid or expired token presented")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, **_401) from None
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, **_401)

    try:
        parsed_id = int(user_id)
    except (TypeError, ValueError):
        parsed_id = None
    user = (
        db.query(User)
        .options(
            joinedload(User.person)
            .joinedload(Person.assignments)
            .joinedload(UserAssignment.role),
            joinedload(User.person)
            .joinedload(Person.assignments)
            .joinedload(UserAssignment.class_),
            joinedload(User.teacher),
            joinedload(User.boy),
        )
        .filter(User.id == parsed_id)
        .first()
        if parsed_id is not None
        else None
    )
    if user is None:
        logger.warning("Token references unknown user id=%s", user_id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer exists",
            headers={"WWW-Authenticate": "Bearer"},
        )

    selected = _requested_church_id(request)
    if selected is not None and user.role == RoleEnum.SUPER_ADMIN:
        user.selected_church_id = selected

    request.state.user_info = f"{user.phone} (id={user.id})"
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    ensure_roles(current_user, *MANAGERS)
    return current_user
