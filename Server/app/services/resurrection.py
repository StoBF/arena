"""Legacy read API; neither an artifact string nor an opponent ID is a fatal result."""
from fastapi import HTTPException
from sqlalchemy import select

from app.database.models.hero import Hero
from app.domain.management_health import health_reference
from app.schemas.hero import HeroStatusResponse
from app.services.base_service import BaseService


def retired_life_write():
    raise HTTPException(410, detail={
        "code": "LEGACY_LIFE_WRITE_RETIRED",
        "message": "Для зміни стану життя потрібна підтверджена бойова подія. Стару операцію вимкнено.",
    })


class ResurrectionService(BaseService):
    async def resurrect(self, hero_id: int, owner_id: int, artifact_code: str):
        retired_life_write()

    async def kill_hero(self, hero_id: int, death_cause: str = "unknown"):
        retired_life_write()

    async def apply_damage(self, hero_id: int, damage: int):
        retired_life_write()

    async def get_status(self, hero_id: int, owner_id: int) -> HeroStatusResponse:
        hero = await self.session.scalar(select(Hero).where(
            Hero.id == hero_id, Hero.owner_id == owner_id, Hero.is_deleted.is_(False)
        ).execution_options(populate_existing=True))
        if not hero:
            raise HTTPException(404, "Hero not found")
        from app.services.hero_hp import hero_view
        recovery = hero_view(hero)
        return HeroStatusResponse(
            hero_id=hero.id, name=hero.name, condition=hero.condition,
            is_dead=hero.is_dead, is_permadead=hero.is_permadead,
            current_hp=recovery["current_hp"] if recovery else hero.current_hp,
            max_hp=health_reference(hero).max_hp, hp_recovery=recovery,
            resurrection_count=hero.resurrection_count or 0,
            death_cause=hero.death_cause, dead_at=hero.dead_at,
        )
