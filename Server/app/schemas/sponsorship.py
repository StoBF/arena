from datetime import datetime, timezone
import re
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.domain.sponsorship import PLACEMENTS

Locale = Literal["en", "uk", "pl"]
Context = Literal["hub", "auction", "hero_generation", "healing", "match", "raid"]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def plain_text(value: str) -> str:
    if any(ord(c) < 32 and c not in "\n\t" for c in value) or "<" in value or ">" in value:
        raise ValueError("Plain text only; markup and control characters are not allowed")
    return value


class SponsorIn(StrictInput):
    code: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,63}$")
    display_name: str = Field(min_length=1, max_length=128)
    legal_identity: str | None = Field(None, max_length=256)
    category: Literal["demo", "sports", "education", "technology", "arts"]
    approved_domains: list[str] = Field(default_factory=list, max_length=8)
    contact_metadata: dict[Literal["email", "contact_name"], str] = Field(default_factory=dict)
    demo: bool = False

    @field_validator("display_name", "legal_identity")
    @classmethod
    def validate_text(cls, value):
        return plain_text(value) if value is not None else value

    @field_validator("approved_domains")
    @classmethod
    def domains(cls, values):
        result = []
        for value in values:
            value = value.lower()
            if len(value) > 253 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", value):
                raise ValueError("Use exact ASCII DNS hostnames, without wildcards, URLs, ports or paths")
            if value.endswith((".local", ".localhost", ".internal")) or all(part.isdigit() for part in value.split(".")):
                raise ValueError("Local hosts and IP literals are not advertiser domains")
            result.append(value)
        if len(set(result)) != len(result):
            raise ValueError("Duplicate domain")
        return result

    @field_validator("contact_metadata")
    @classmethod
    def contact(cls, value):
        if any(len(item) > 256 for item in value.values()):
            raise ValueError("Contact field too long")
        return {key: plain_text(item) for key, item in value.items()}

    @model_validator(mode="after")
    def demo_category(self):
        if (self.category == "demo") != self.demo:
            raise ValueError("Demo category and demo disclosure flag must agree")
        return self


class CampaignIn(StrictInput):
    sponsor_id: int = Field(gt=0)
    code: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,63}$")
    name: str = Field(min_length=1, max_length=128)
    starts_at: datetime
    ends_at: datetime
    placement_codes: list[str] = Field(min_length=1, max_length=len(PLACEMENTS))
    locales: list[Locale] = Field(min_length=1, max_length=3)
    priority: int = Field(default=0, ge=0, le=100)
    destination_url: str | None = Field(None, max_length=512)
    contract_reference: str | None = Field(None, max_length=128)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def timestamps(cls, value):
        if value.tzinfo is None:
            raise ValueError("An explicit UTC offset is required")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    @field_validator("placement_codes")
    @classmethod
    def placements(cls, values):
        if len(set(values)) != len(values) or any(value not in PLACEMENTS for value in values):
            raise ValueError("Unknown or duplicate placement")
        return values

    @field_validator("name", "contract_reference")
    @classmethod
    def text(cls, value):
        return plain_text(value) if value else value

    @field_validator("destination_url")
    @classmethod
    def destination(cls, value):
        if value is None:
            return value
        parts = urlsplit(value)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443) or parts.query or parts.fragment or any(ord(c) < 33 for c in value) or "\\" in value:
            raise ValueError("Use HTTPS without credentials, tracking query, fragment or nonstandard port")
        return value

    @model_validator(mode="after")
    def period(self):
        if self.ends_at <= self.starts_at or len(set(self.locales)) != len(self.locales):
            raise ValueError("Invalid campaign period or duplicate locale")
        return self


class CreativeIn(StrictInput):
    campaign_id: int = Field(gt=0)
    format: Literal["image", "text"]
    asset_key: str | None = Field(None, pattern=r"^[a-z0-9_-]{1,64}$")
    text: str | None = Field(None, min_length=1, max_length=240)
    alt_text: str = Field(min_length=1, max_length=200)
    locale: Locale

    @field_validator("alt_text", "text")
    @classmethod
    def text_only(cls, value):
        return plain_text(value) if value else value

    @model_validator(mode="after")
    def asset(self):
        if self.format == "image" and (not self.asset_key or self.text is not None):
            raise ValueError("Image creatives select one approved local asset")
        if self.format == "text" and (not self.text or self.asset_key is not None):
            raise ValueError("Text creatives require plain text and no asset")
        return self


class TransitionIn(StrictInput):
    expected_version: int = Field(gt=0)
    status: Literal["draft", "pending_review", "approved", "active", "paused", "expired"]
    review_note: str | None = Field(None, max_length=512)


class ReviewIn(StrictInput):
    expected_version: int = Field(gt=0)
    status: Literal["approved", "rejected"]
    review_note: str = Field(min_length=1, max_length=512)


class SponsorStatusIn(StrictInput):
    expected_version: int = Field(gt=0)
    status: Literal["active", "paused"]


def canonical_raid_room_id(value):
    if value is None:
        return None
    if type(value) is not str:
        raise ValueError("Canonical Raid room ID must be a UUID string")
    try:
        if str(UUID(value)) != value:
            raise ValueError("Use the exact lowercase canonical Raid room UUID")
    except (ValueError, AttributeError) as exc:
        raise ValueError("Use the exact lowercase canonical Raid room UUID") from exc
    return value


def validate_room_namespace(payload):
    if payload.context == "match":
        valid = payload.room_id is not None and payload.raid_room_id is None
    elif payload.context == "raid":
        valid = payload.raid_room_id is not None and payload.room_id is None
    else:
        valid = payload.room_id is None and payload.raid_room_id is None
    if not valid:
        raise ValueError("Use only the room identifier belonging to the explicit context")
    return payload


class PresentationIn(StrictInput):
    context: Context
    locale: Locale = "en"
    room_id: int | None = Field(None, gt=0)
    raid_room_id: str | None = Field(None, strict=True)

    _raid_uuid = field_validator("raid_room_id", mode="before")(canonical_raid_room_id)
    _room_namespace = model_validator(mode="after")(validate_room_namespace)


class DisplayIn(StrictInput):
    presentation_nonce: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    placement_code: str = Field(max_length=48)

    @field_validator("placement_code")
    @classmethod
    def placement(cls, value):
        if value not in PLACEMENTS:
            raise ValueError("Unknown placement")
        return value


class BindingIn(StrictInput):
    context: Literal["match", "raid"] = "match"
    locale: Locale = "en"
    room_id: int | None = Field(None, gt=0)
    raid_room_id: str | None = Field(None, strict=True)
    campaign_id: int = Field(gt=0)

    _raid_uuid = field_validator("raid_room_id", mode="before")(canonical_raid_room_id)
    _room_namespace = model_validator(mode="after")(validate_room_namespace)
