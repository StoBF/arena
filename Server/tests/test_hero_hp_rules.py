"""Arithmetic of lost HP: one hour from 0 to 100 %, a proportional price, a 10 % floor."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.domain import hero_hp
from app.services import hero_hp as service

RULES = service.rules()
NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)


def hero(ppm=None, *, current=200, maximum=200, minutes=0, dead=False, naive=False):
    marked = NOW - timedelta(minutes=minutes)
    return SimpleNamespace(battle_hp_ppm=ppm, current_hp=current, max_hp_override=maximum, stats=None,
        hero_generation_level=1, is_dead=dead, is_permadead=False,
        hp_marked_at=marked.replace(tzinfo=None) if naive else marked)


def share(row, later=0):
    return hero_hp.current_share(row, NOW + timedelta(minutes=later), RULES)


def test_owner_rules_are_the_configured_ones():
    assert (RULES.full_recovery_seconds, RULES.full_restore_gold, RULES.min_after_battle_ppm) == (3600, 100, 100_000)
    assert settings.HERO_HP_PERSISTENCE_ENABLED is False, "The switch must be off by default"


@pytest.mark.parametrize("start,minutes,percent", [
    (100_000, 0, 10), (100_000, 6, 20), (100_000, 30, 60), (100_000, 53, 98), (100_000, 54, 100),
    (100_000, 600, 100), (500_000, 15, 75), (500_000, 30, 100), (1_000_000, 0, 100)])
@pytest.mark.parametrize("naive", [False, True])
def test_even_recovery_by_elapsed_time(start, minutes, percent, naive):
    ppm = share(hero(start, minutes=minutes, naive=naive))
    assert ppm * 100 // hero_hp.FULL == percent


def test_zero_to_full_takes_exactly_one_hour():
    assert hero_hp.recovered(0, NOW, NOW + timedelta(minutes=30), RULES) == 500_000
    assert hero_hp.recovered(0, NOW, NOW + timedelta(seconds=3599), RULES) < hero_hp.FULL
    assert hero_hp.recovered(0, NOW, NOW + timedelta(hours=1), RULES) == hero_hp.FULL
    assert hero_hp.seconds_to_full(0, RULES) == 3600


def test_clock_that_goes_back_never_takes_hp_away():
    assert share(hero(400_000), later=-30) == 400_000


@pytest.mark.parametrize("missing_percent,price", [(100, 100), (90, 90), (50, 50), (33, 33), (1, 1), (0, 0)])
def test_price_is_proportional_to_lost_hp(missing_percent, price):
    assert hero_hp.restore_price(hero_hp.FULL - missing_percent * 10_000, RULES) == price


def test_a_part_of_a_coin_is_rounded_up_and_is_never_free():
    assert hero_hp.restore_price(hero_hp.FULL - 1, RULES) == 1
    assert hero_hp.restore_price(hero_hp.FULL - 10_001, RULES) == 2


@pytest.mark.parametrize("left,maximum,expected", [(0, 200, 100_000), (1, 200, 100_000), (20, 200, 100_000),
                                                   (21, 200, 105_000), (100, 200, 500_000), (200, 200, 1_000_000)])
def test_at_least_ten_percent_is_left_after_a_battle(left, maximum, expected):
    assert hero_hp.after_battle(left, maximum, RULES) == expected


def test_unhealed_hero_is_never_shown_or_started_as_full():
    assert hero_hp.points(999_999, 200) == 199
    assert hero_hp.points(1_000_000, 200) == 200
    assert hero_hp.points(1, 200) == 1
    assert hero_hp.points(100_000, 173) == 17


def test_existing_partial_hero_keeps_its_hp_and_recovers_from_it():
    assert share(hero(current=50, maximum=200)) == 250_000
    assert share(hero(current=50, maximum=200, minutes=15)) == 500_000
    assert share(hero(current=0, maximum=200, dead=True, minutes=600)) == 0


def test_hero_with_a_broken_health_record_is_not_weakened():
    assert share(hero(current=300, maximum=200)) == hero_hp.FULL


def test_switched_off_shows_nothing_and_starts_battles_as_before(monkeypatch):
    row, snapshot = hero(100_000), object()
    monkeypatch.setattr(settings, "HERO_HP_PERSISTENCE_ENABLED", False)
    assert service.hero_view(row) is None and service.view(row, 200) is None and service.row_view({}) is None
    assert service.at_battle_start(snapshot, row) is snapshot


def test_view_for_the_player(monkeypatch):
    monkeypatch.setattr(settings, "HERO_HP_PERSISTENCE_ENABLED", True)
    assert service.hero_view(hero(500_000), NOW) == dict(current_hp=100, max_hp=200, percent=50, full=False,
                                                         seconds_to_full=1800, restore_gold=50)
    assert service.hero_view(hero(), NOW) == dict(current_hp=200, max_hp=200, percent=100, full=True,
                                                  seconds_to_full=0, restore_gold=0)
    assert service.hero_view(hero(dead=True, current=0), NOW)["restore_gold"] is None


def test_only_heroes_close_the_bets():
    def actor(start, kind="player_hero"):
        return dict(starting_hp=start, max_hp=200, snapshot_diagnostics=dict(actor_type=kind))

    def unhealed(*actors):
        return service.frozen_unhealed(dict(initial_state=dict(participants=list(actors))))
    assert not unhealed(actor(200), actor(200))
    assert unhealed(actor(200), actor(199))
    assert not unhealed(actor(200), actor(150, "raid_boss"))
