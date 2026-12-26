from pydantic import BaseModel, EmailStr, Field, field_validator, ConfigDict
from typing import Optional
from decimal import Decimal
import re

_NICKNAME_RE = re.compile(r'^[A-Za-z0-9_\-]{2,32}$')


class UserCreate(BaseModel):
    email: EmailStr = Field(...)
    username: str = Field(..., min_length=3, max_length=32)
    # nickname: player-facing display name, shown in chat/leaderboards/auction
    nickname: str = Field(..., min_length=2, max_length=32)
    password: Optional[str] = Field(None, min_length=6, max_length=128)

    @field_validator('nickname')
    @classmethod
    def validate_nickname(cls, v: str) -> str:
        v = v.strip()
        if not _NICKNAME_RE.match(v):
            raise ValueError(
                'Nickname must be 2-32 characters: letters, digits, underscore or hyphen only'
            )
        return v


class UserLogin(BaseModel):
    login: str = Field(..., min_length=3, max_length=128)
    password: Optional[str] = Field(None, min_length=6, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    email: EmailStr = Field(...)
    username: Optional[str] = Field(None)
    nickname: Optional[str] = Field(None)


class UserWithBalance(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    email: EmailStr = Field(...)
    username: Optional[str] = Field(None)
    nickname: Optional[str] = Field(None)
    balance: Decimal = Field(..., decimal_places=2)
    reserved: Decimal = Field(..., decimal_places=2)


class TokenResponse(BaseModel):
    access_token: str = Field(...)
    refresh_token: str = Field(...)
    token_type: str = Field(...)


class TokenRefreshResponse(BaseModel):
    access_token: str = Field(...)
    token_type: str = Field(...)
