"""Only item ownership/equipment operations may change the combat input here."""
import json
import os
from pathlib import Path
import time

import pytest

from app.database.models.hero import Hero, HeroStats
from app.database.models.models import Item
from app.database.session import AsyncSessionLocal
from app.services.combat_v2.dodge_learning import drill_initial, episode, protocol
from app.services.combat_v2.hero_profile import preview_snapshot, PVP_LEGACY
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.services.equipment import EquipmentService
from app.services.hero_training import _capture
from tests.test_equipment_physical_integrity import setup


async def projection(hero_id):
    async with AsyncSessionLocal() as db:
        hero = (await CombatSnapshotBuilder(db)._load_roster_heroes([hero_id]))[hero_id]
        frozen, _ = await _capture(db, hero)
        data = preview_snapshot(hero, PVP_LEGACY).model_dump(mode="json")
        assert data == frozen["snapshot"] and frozen["exercise"] == "visible_dodge_1v1_v2"
        return data, frozen


@pytest.mark.asyncio
@pytest.mark.parametrize("base,delays", [(9, [3, 2]), (10, [2, 2])])
async def test_real_agility_item_reacts_at_combined_twenty(async_session, base, delays):
    uid, hid, template_id, iid = await setup(async_session, complete_grid=False)
    hero = await async_session.get(Hero, hid)
    hero.current_hp = 140
    async_session.add(HeroStats(hero_id=hid, health=100, stamina=100, vision=10,
                                agility=base, speed=10, defense=10, willpower=5, luck=5))
    item = await async_session.get(Item, template_id)
    item.bonus_agility, item.bonus_defense = 1, 0
    await async_session.commit()
    await async_session.refresh(item)
    revision = item.property_revision
    await async_session.rollback()

    raw, a = await projection(hid)
    assert a["sources"] == []
    await EquipmentService(async_session).equip_item_instance(
        hid, uid, iid, "helmet", 1, expected_template_revision=revision)
    await async_session.commit()
    equipped, b = await projection(hid)
    assert b["sources"][0]["item_instance_id"] == iid
    assert a["protocol"]["scope"] != b["protocol"]["scope"]
    assert raw["agility_base"] == equipped["agility_base"] == base
    assert raw["equipment_bonus"].get("agility", 0) == 0
    assert equipped["equipment_bonus"]["agility"] == 1
    assert raw["starting_stamina"] == equipped["starting_stamina"] == 100
    # Fixed independent v1 diagnostic entries; compare only observed latency,
    # never use any result in fitting or in the sealed generalization sample.
    measured = []
    for spec in protocol()["episodes"][:16]:
        pair = [episode(drill_initial(snapshot, spec), "baseline") for snapshot in (raw, equipped)]
        measured.append([r["detail"]["reaction_delay"] if r["detail"] else None for r in pair])
    paired = [row for row in measured if None not in row]
    assert paired and all(row == delays for row in paired)
    current = os.getenv("STAGE32_EVIDENCE_DIRECTORY")
    where = current or os.getenv("STAGE31_EVIDENCE_DIRECTORY")
    if where:
        out = Path(where).resolve()
        assert out.parent == Path(__file__).resolve().parents[2] / "artifacts"
        assert out.name.startswith("stage3_2-" if current else "stage3_1-")
        path = out / f"agility-{base}-{time.time_ns()}.json"
        path.write_text(json.dumps(dict(combined=[base+10, base+11], item=iid,
                bonus=1, observations=measured, paired=len(paired), expected=delays)), encoding="utf-8")
