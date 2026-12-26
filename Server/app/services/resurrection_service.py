"""Compatibility boundary for the retired material/roll resurrection path."""
from app.services.resurrection import ResurrectionService as HeroStatus, retired_life_write


class ResurrectionService:
    def __init__(self, db):
        self.db = db

    async def get_resurrection_status(self, hero_id: int, user_id: int) -> dict:
        hero = await HeroStatus(self.db).get_status(hero_id, user_id)
        return {"eligible": False, "hero_id": hero_id,
                "code": "LEGACY_LIFE_WRITE_RETIRED" if hero.is_dead else "LIFE_NOT_DEAD",
                "reason": "Legacy resurrection is retired" if hero.is_dead else "Hero is alive"}

    async def attempt_craft(self, hero_id: int, user_id: int):
        retired_life_write()

    async def mark_dead(self, hero_id: int, death_cause: str = "killed_in_battle"):
        retired_life_write()

    async def expire_dead_heroes(self):
        retired_life_write()
