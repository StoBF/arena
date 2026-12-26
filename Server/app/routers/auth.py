from fastapi import APIRouter, Depends, HTTPException, Body, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from app.database.session import get_session
from app.schemas.user import (
    UserCreate,
    UserLogin,
    UserOut,
    UserWithBalance,
    TokenResponse,
    TokenRefreshResponse,
    normalize_email,
)
from app.database.models.user import User
from app.services.auth import AuthService
from app.auth import get_current_user
from app.core.config import settings
from app.services.session_registry import active_session_registry
from app.utils.jwt import decode_refresh_token
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
import logging

router = APIRouter()
logger = logging.getLogger(__name__)

limiter = Limiter(key_func=get_remote_address)


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    """
    Centralized refresh cookie configuration.
    Uses environment-driven flags so local HTTP development works on Windows,
    while production can enforce secure cookies.
    """
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        max_age=7 * 24 * 60 * 60,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )


def _extract_refresh_token(request: Request, body_token: str | None) -> str | None:
    """
    Refresh token lookup order:
    1) HTTP-only cookie (preferred)
    2) JSON body token (for native clients)
    3) Authorization: Bearer <refresh_token>
    """
    token = request.cookies.get("refresh_token")
    if token:
        return token

    if body_token:
        return body_token

    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header.split(" ", 1)[1].strip() or None

    return None


def _extract_access_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
        return token or None
    return None

@router.post(
    "/register",
    response_model=UserOut,
    summary="Register a new user",
    description=(
        "Registers a new user with email, required nickname, and password. "
        "New accounts receive 1000 starting gold. "
        "Rate limited to 5 requests per minute."
    ),
)
@limiter.limit("5/minute")
async def register(user: UserCreate, request: Request, db: AsyncSession = Depends(get_session)):
    svc = AuthService(db)

    email = normalize_email(str(user.email))
    nickname = user.nickname.strip()

    if await svc.get_user_by_email(email):
        raise HTTPException(
            status_code=409,
            detail={"code": "EMAIL_ALREADY_EXISTS", "message": "Email is already registered"},
        )

    if await svc.get_user_by_nickname(nickname):
        raise HTTPException(
            status_code=409,
            detail={"code": "NICKNAME_ALREADY_EXISTS", "message": "Nickname is already taken"},
        )

    logger.info(
        "[AUTH_REGISTER] email=%r nickname=%r",
        email, nickname,
    )

    try:
        # The username column is a legacy storage alias and is kept equal to
        # the canonical nickname for every new account.
        new_user = await svc.create_user(
            email=email,
            username=nickname,
            password=user.password,
            nickname=nickname,
        )
    except IntegrityError as exc:
        await db.rollback()
        constraint = str(getattr(getattr(exc, "orig", None), "constraint_name", "") or exc)
        lowered = constraint.lower()
        if "email" in lowered:
            code, message = "EMAIL_ALREADY_EXISTS", "Email is already registered"
        elif "nickname" in lowered or "username" in lowered:
            code, message = "NICKNAME_ALREADY_EXISTS", "Nickname is already taken"
        else:
            logger.warning("[AUTH_REGISTER_CONFLICT] unique constraint rejected registration")
            code, message = "ACCOUNT_CONFLICT", "Account details conflict with an existing account"
        raise HTTPException(status_code=409, detail={"code": code, "message": message}) from None
    return new_user

@router.post(
    "/login",
    response_model=TokenResponse,
    summary="User login",
    description="Authenticates a user with email or nickname and password. Returns access token in response body and refresh token in an HTTP-only cookie."
)
@limiter.limit("5/minute")
async def login(login_data: UserLogin, request: Request, response: Response, db: AsyncSession = Depends(get_session)):
    user = await AuthService(db).authenticate_user(login_data.login, login_data.password)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    
    tokens = AuthService(db).generate_tokens(user)
    active_session_registry.register_access_token(tokens["access_token"])
    
    # Set refresh token in HTTP-only secure cookie (more secure than including in response body)
    # HttpOnly prevents JavaScript from accessing it
    # Secure only sends over HTTPS
    # SameSite=Strict prevents CSRF attacks
    _set_refresh_cookie(response, tokens["refresh_token"])
    
    logger.info(f"[AUTH_LOGIN_SUCCESS] user_id={user.id} family={tokens.get('family')}")
    
    # Return only access token to client (refresh token is in cookie)
    return {
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],  # Also in response for clients that need it
        "token_type": "bearer"
    }

@router.post(
    "/google-login",
    response_model=TokenResponse,
    summary="Login with Google",
    description="Unavailable until Google identity verification is configured. Use email or nickname and password."
)
@limiter.limit("5/minute")
async def google_login(request: Request, response: Response, google_token: str = Body(...), db: AsyncSession = Depends(get_session)):
    # No provider verifier, audience or issuer is configured in this server.
    # Treating the submitted string as an email allowed anyone to impersonate
    # an existing account, including an administrator, without a password.
    # Keep the compatibility route explicit and fail closed until a real
    # provider integration validates the identity before account lookup.
    raise HTTPException(status_code=503, detail={
        "code": "GOOGLE_LOGIN_NOT_CONFIGURED",
        "message": "Google sign-in is unavailable; use email or nickname and password",
    })

@router.post(
    "/refresh",
    response_model=TokenRefreshResponse,
    summary="Refresh access token",
    description="Refreshes the access token using refresh token from HTTP-only cookie. Returns new access token and sets new refresh token in cookie."
)
@limiter.limit("5/minute")
async def refresh_token(request: Request, response: Response, db: AsyncSession = Depends(get_session)):
    # Accept token from cookie (preferred), request body, or Authorization header.
    body: dict | None = None
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            parsed = await request.json()
            if isinstance(parsed, dict):
                body = parsed
        except Exception:
            body = None
    body_token = body.get("refresh_token") if isinstance(body, dict) else None
    refresh_token_cookie = _extract_refresh_token(request, body_token)
    
    if not refresh_token_cookie:
        logger.warning(f"[AUTH_REFRESH_FAILED] no_refresh_token_provided")
        raise HTTPException(status_code=401, detail="Refresh token not provided")
    
    # Validate account state before rotating.  Refresh tokens carry only the
    # immutable user id; disabled/missing accounts cannot refresh.
    refresh_payload = decode_refresh_token(refresh_token_cookie)
    if not refresh_payload or "sub" not in refresh_payload:
        raise HTTPException(status_code=401, detail="Refresh token invalid or expired")
    try:
        refreshed_user = await db.get(User, int(refresh_payload["sub"]))
    except (TypeError, ValueError):
        refreshed_user = None
    if not refreshed_user or not refreshed_user.is_active:
        raise HTTPException(status_code=401, detail="Refresh token invalid or expired")

    # Validate and create new tokens (with token rotation)
    result = AuthService(db).refresh_access_token(refresh_token_cookie)
    
    if not result:
        logger.warning(f"[AUTH_REFRESH_FAILED] invalid_refresh_token")
        raise HTTPException(status_code=401, detail="Refresh token invalid or expired")
    
    # Set NEW refresh token in HTTP-only cookie (token rotation)
    # This invalidates the old cookie and provides a new one
    _set_refresh_cookie(response, result["refresh_token"])
    active_session_registry.register_access_token(result["access_token"])

    old_access_token = _extract_access_token(request)
    if old_access_token:
        active_session_registry.unregister_access_token(old_access_token)
    
    logger.info(f"[AUTH_REFRESH_SUCCESS] user_id={result.get('user_id')} family={result.get('family')}")
    
    # Return new access token to client
    return {
        "access_token": result["access_token"],
        "token_type": "bearer"
    }


@router.post(
    "/logout",
    summary="User logout",
    description="Logs out current user, clears refresh cookie, and removes active access token from in-memory registry."
)
async def logout(request: Request, response: Response, _user=Depends(get_current_user)):
    access_token = _extract_access_token(request)
    if access_token:
        active_session_registry.unregister_access_token(access_token)

    response.delete_cookie(
        key="refresh_token",
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )
    return {"status": "ok"}


@router.get(
    "/me",
    response_model=UserWithBalance,
    summary="Get current user profile",
    description="Returns the authenticated user's canonical id, email, nickname and balances. Legacy accounts without a nickname return null nickname until explicitly completed."
)
async def get_me(user=Depends(get_current_user)):
    return user
