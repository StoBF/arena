"""Explicit, additive installation of exactly the three local MVP pulses."""
from sqlalchemy import select, text

from app.core.mvp_pulse_catalogue import CATALOGUE_DEFINITIONS, CATALOGUE_DIGEST, CATALOGUE_REVISION
from app.database.models.hero import SkillsCatalog


class CatalogueConflict(ValueError):
    def __init__(self, conflicts):
        self.conflicts = conflicts
        super().__init__("Existing MVP pulse definitions conflict with source content")


async def install_mvp_pulses(session):
    """Flush fixed rows in the caller's transaction; never update existing rows.

    The command owns commit/rollback. Compare the whole fixed definition before
    adding anything, including descriptive fields and all schema behaviour flags.
    Unrelated catalogue rows are retained. No hero/account tables are written.
    """
    if session.bind.dialect.name != "postgresql":
        raise RuntimeError("MVP pulse installation requires the guarded PostgreSQL route")
    from app.services.combat_v2.profile_catalog import published_pulses
    published_pulses(CATALOGUE_DEFINITIONS)
    await session.execute(text("LOCK TABLE skills_catalog IN SHARE ROW EXCLUSIVE MODE"))
    rows = list((await session.scalars(select(SkillsCatalog))).all())
    existing = {row.skill_code: row for row in rows}
    conflicts = {}
    for definition in CATALOGUE_DEFINITIONS:
        row = existing.get(definition["skill_code"])
        if row is not None:
            changed = [
                key for key, value in definition.items()
                if getattr(getattr(row, key), "value", getattr(row, key)) != value
            ]
            if changed:
                conflicts[definition["skill_code"]] = changed
    if conflicts:
        raise CatalogueConflict(conflicts)
    inserted = []
    for definition in CATALOGUE_DEFINITIONS:
        if definition["skill_code"] not in existing:
            session.add(SkillsCatalog(**definition))
            inserted.append(definition["skill_code"])
    await session.flush()
    return dict(
        revision=CATALOGUE_REVISION, digest=CATALOGUE_DIGEST,
        before_count=len(rows), after_count=len(rows) + len(inserted), inserted=inserted,
        already_present=[definition["skill_code"] for definition in CATALOGUE_DEFINITIONS
                         if definition["skill_code"] in existing],
        unrelated_codes=sorted(set(existing) - {entry["skill_code"] for entry in CATALOGUE_DEFINITIONS}),
    )
