"""Canonical account and authentication API schemas.

``nickname`` is the only public player identity in the new contract.  The
database still carries ``username`` for pre-cutover rows, but it is not an
accepted registration field and is not used by the canonical client.
"""

from decimal import Decimal
import re
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


# The product deliberately uses a small, deterministic ASCII alphabet for
# public names.  This avoids locale-specific case-folding and confusable
# characters while the database enforces case-insensitive uniqueness.
_NICKNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,30}[A-Za-z0-9]$")


def normalize_email(value: str) -> str:
    """Return the canonical email lookup form."""
    return value.strip().lower()


def normalize_nickname(value: str) -> str:
    """Trim and validate a nickname without changing display casing.

    The returned value is the persisted display form.  ``nickname_key`` is
    used for lookup/uniqueness and is intentionally case-insensitive.
    """
    if not isinstance(value, str):
        raise ValueError("NICKNAME_REQUIRED")
    candidate = value.strip()
    if candidate == "":
        raise ValueError("NICKNAME_REQUIRED")
    if len(candidate) < 3:
        raise ValueError("NICKNAME_TOO_SHORT")
    if len(candidate) > 32:
        raise ValueError("NICKNAME_TOO_LONG")
    if any(ord(char) < 32 or ord(char) == 127 for char in candidate):
        raise ValueError("NICKNAME_INVALID")
    if _NICKNAME_RE.fullmatch(candidate) is None:
        raise ValueError("NICKNAME_INVALID")
    return candidate


def nickname_key(value: str) -> str:
    """Return the deterministic database comparison form."""
    return normalize_nickname(value).casefold()


class UserCreate(BaseModel):
    """Canonical registration payload.

    ``extra=forbid`` is intentional: old ``username``-only registrations are
    rejected instead of silently creating an account without a public name.
    """

    model_config = ConfigDict(extra="forbid")

    email: EmailStr = Field(..., description="Private sign-in and recovery identifier")
    nickname: str = Field(
        ...,
        min_length=3,
        max_length=32,
        description="Required unique public player name",
    )
    password: str = Field(..., min_length=6, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def canonical_email(cls, value: str) -> str:
        if not isinstance(value, str):
            return value
        return normalize_email(value)

    @field_validator("nickname", mode="before")
    @classmethod
    def canonical_nickname(cls, value: str) -> str:
        return normalize_nickname(value)


class UserLogin(BaseModel):
    """Login accepts one identifier field: email or public nickname."""

    model_config = ConfigDict(extra="forbid")

    login: str = Field(..., min_length=3, max_length=128)
    password: str = Field(..., min_length=6, max_length=128)

    @field_validator("login", mode="before")
    @classmethod
    def trim_login(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    email: EmailStr = Field(...)
    nickname: Optional[str] = Field(
        None,
        description="Public name; null only for an explicitly incomplete legacy account",
    )


class UserWithBalance(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    email: EmailStr = Field(...)
    nickname: Optional[str] = Field(
        None,
        description="Public name; null only for an explicitly incomplete legacy account",
    )
    balance: Decimal = Field(..., decimal_places=2)
    reserved: Decimal = Field(..., decimal_places=2)


class TokenResponse(BaseModel):
    access_token: str = Field(...)
    refresh_token: str = Field(...)
    token_type: str = Field(...)


class TokenRefreshResponse(BaseModel):
    access_token: str = Field(...)
    token_type: str = Field(...)
