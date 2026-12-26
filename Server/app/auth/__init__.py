from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.session import get_session
from app.database.models.user import User
from app.utils.jwt import decode_access_token
from app.services.session_registry import active_session_registry
from sqlalchemy.future import select

import logging

logger = logging.getLogger(__name__)


def _subject(payload) -> int:
    try:
        if not payload or "role" not in payload:
            raise ValueError()
        user_id = int(payload["sub"])
        if user_id <= 0:
            raise ValueError()
        return user_id
    except (KeyError, ValueError, TypeError):
        logger.warning("auth.access_rejected reason=missing_or_invalid_identity")
        raise HTTPException(status_code=401, detail="Invalid token") from None


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

async def require_current_operator(db: AsyncSession, actor_id: int, *, admin_only: bool = False) -> str:
    """Revalidate against the active account and hold its role through this write."""
    role = await db.scalar(select(User.role).where(
        User.id == actor_id, User.is_active.is_(True)
    ).with_for_update(read=True))
    if role not in (("admin",) if admin_only else ("admin", "moderator")):
        raise HTTPException(403, detail={"code": "CURRENT_OPERATOR_REQUIRED"})
    return role


async def get_current_user_info(
    token: str = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_session),
):
    payload = decode_access_token(token)
    if not payload or "sub" not in payload or "role" not in payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    active_session_registry.register_access_token(token)
    active_session_registry.touch_access_token(token)
    user_id = _subject(payload)
    user = await session.get(User, user_id, populate_existing=True)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account disabled")
    # ``get_current_user_info`` is used by mutation routers that open an
    # explicit transaction of their own.  End the read-only auth transaction
    # so authentication does not change those routers' transaction semantics.
    role = user.role
    await session.rollback()
    return {"user_id": user_id, "role": role}

async def get_current_user(
    required_role: str = "user",
    token: str = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_session),
):
    """
    Повертає повний об'єкт User з БД. Якщо потрібен лише user_id/role, використовуйте get_current_user_info.
    """
    payload = decode_access_token(token)
    if not payload or "sub" not in payload or "role" not in payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    active_session_registry.register_access_token(token)
    active_session_registry.touch_access_token(token)
    user_id = _subject(payload)
    # Отримати користувача з БД
    user = await session.get(User, user_id, populate_existing=True)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=401, detail="Account disabled")
    if required_role == "admin" and user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    if required_role == "moderator" and user.role not in ("admin", "moderator"):
        raise HTTPException(status_code=403, detail="Moderator privileges required")
    return user

# Псевдонім для залежності (щоб не ламати старий код)
authenticated_user = get_current_user
