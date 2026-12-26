from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime
from typing import Optional

class ChatMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    channel: str = Field(...)
    sender_id: int = Field(...)
    recipient_id: Optional[int] = Field(None)
    text: str = Field(...)
    created_at: datetime = Field(...)
    nickname: Optional[str] = Field(None, description="Sender display name when available")
    username: Optional[str] = Field(None, description="Sender login name when available")
    delivery_id: Optional[int] = Field(None, description="Private unread receipt, visible only to its recipient")


class PrivateReadRequest(BaseModel):
    sender_id: int = Field(..., strict=True, gt=0)
    through_delivery_id: int = Field(..., strict=True, gt=0)


class OfflineMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    sender_id: int = Field(...)
    recipient_id: int = Field(...)
    text: str = Field(...)
    created_at: datetime = Field(...)
    delivered: bool = Field(...)
