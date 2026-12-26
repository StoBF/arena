"""Unit tests for tactical roster engagement validation (mocked DB snapshot)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.services.hero_operational_state import (
    HeroOperationalSnapshot,
    validate_hero_for_combat_engagement,
    validate_hero_for_room_member_actions,
)


class _FakeHero:
    __slots__ = ("id", "name", "is_deleted", "is_on_auction", "is_dead", "is_permadead")

    def __init__(self, hero_id: int) -> None:
        self.id = hero_id
        self.name = "TestHero"
        self.is_deleted = False
        self.is_on_auction = False
        self.is_dead = False
        self.is_permadead = False


def test_combat_engagement_allows_same_room_when_flag_set() -> None:
    async def _t() -> None:
        snap = HeroOperationalSnapshot(
            in_queue=False,
            queue_entry_id=None,
            active_room_id=16,
            active_room_status="waiting",
        )
        with patch(
            "app.services.hero_operational_state.fetch_hero_operational_snapshot",
            new_callable=AsyncMock,
            return_value=snap,
        ):
            await validate_hero_for_combat_engagement(
                AsyncMock(), _FakeHero(101), allow_tactical_room_id=16
            )

    asyncio.run(_t())


def test_combat_engagement_blocks_other_room_without_allow() -> None:
    async def _t() -> None:
        snap = HeroOperationalSnapshot(
            in_queue=False,
            queue_entry_id=None,
            active_room_id=16,
            active_room_status="waiting",
        )
        with patch(
            "app.services.hero_operational_state.fetch_hero_operational_snapshot",
            new_callable=AsyncMock,
            return_value=snap,
        ):
            with pytest.raises(HTTPException) as ei:
                await validate_hero_for_combat_engagement(AsyncMock(), _FakeHero(101))
            assert ei.value.status_code == 400
            assert "another tactical room" in str(ei.value.detail)

    asyncio.run(_t())


def test_combat_engagement_blocks_other_room_with_mismatched_allow() -> None:
    async def _t() -> None:
        snap = HeroOperationalSnapshot(
            in_queue=False,
            queue_entry_id=None,
            active_room_id=16,
            active_room_status="waiting",
        )
        with patch(
            "app.services.hero_operational_state.fetch_hero_operational_snapshot",
            new_callable=AsyncMock,
            return_value=snap,
        ):
            with pytest.raises(HTTPException) as ei:
                await validate_hero_for_combat_engagement(
                    AsyncMock(), _FakeHero(101), allow_tactical_room_id=99
                )
            assert ei.value.status_code == 400

    asyncio.run(_t())


def test_room_member_actions_allows_same_room() -> None:
    async def _t() -> None:
        snap = HeroOperationalSnapshot(
            in_queue=False,
            queue_entry_id=None,
            active_room_id=16,
            active_room_status="waiting",
        )
        with patch(
            "app.services.hero_operational_state.fetch_hero_operational_snapshot",
            new_callable=AsyncMock,
            return_value=snap,
        ):
            await validate_hero_for_room_member_actions(AsyncMock(), _FakeHero(101), 16)

    asyncio.run(_t())


def test_room_member_actions_blocks_different_room() -> None:
    async def _t() -> None:
        snap = HeroOperationalSnapshot(
            in_queue=False,
            queue_entry_id=None,
            active_room_id=16,
            active_room_status="waiting",
        )
        with patch(
            "app.services.hero_operational_state.fetch_hero_operational_snapshot",
            new_callable=AsyncMock,
            return_value=snap,
        ):
            with pytest.raises(HTTPException) as ei:
                await validate_hero_for_room_member_actions(AsyncMock(), _FakeHero(101), 99)
            assert ei.value.status_code == 400
            assert "another tactical room" in str(ei.value.detail)

    asyncio.run(_t())
