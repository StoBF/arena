from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AuthorityOutcomeMetadata(BaseModel):
    """Validated diagnostic metadata persisted inside a battle recap.

    Extra fields are allowed for mode-specific comparison/invariant details,
    but the operational identity fields below are always required.  This is a
    JSON boundary contract, not a second database source of truth.
    """

    model_config = ConfigDict(extra="allow")

    requested_mode: str = Field(min_length=1)
    effective_mode: str = Field(min_length=1)
    # Both spellings are already present in established recap fixtures and
    # persisted rows; accepting them preserves legacy compatibility while
    # keeping the field constrained to known engines.
    actual_engine: Literal["legacy", "combat-v2", "combat_v2"]
    fallback_reason: str | None = None
    replay_manifest_state: str = Field(min_length=1)
    configuration_source: str = Field(min_length=1)
    battle_uuid: str | None = None
    compatibility_result_count: int = Field(ge=1)


def validate_authority_outcome_metadata(value: dict[str, Any]) -> dict[str, Any]:
    """Validate and return JSON-safe authority metadata for persistence."""

    return AuthorityOutcomeMetadata.model_validate(value).model_dump(mode="json")


__all__ = ["AuthorityOutcomeMetadata", "validate_authority_outcome_metadata"]
