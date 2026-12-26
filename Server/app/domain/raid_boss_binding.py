"""Read-only frozen boss binding. Does not publish content or award progression."""
from dataclasses import dataclass
import hashlib,json
from app.services.combat_v2.raid_profile_contract import RaidAdmissionError,validate_stat_contract


@dataclass(frozen=True, slots=True)
class FrozenBossBinding:
    canonical_json: str
    checksum: str

    @classmethod
    def capture(cls, *, identity_id, incarnation_id, catalog_version, content_version,
                progression_revision, initial_rank, content, combatant):
        if any(type(v) is not str or not v.strip() for v in (identity_id,incarnation_id,catalog_version,content_version)):
            raise ValueError("BOSS_BINDING_ID_INVALID")
        if type(progression_revision) is not int or progression_revision<0:
            raise ValueError("BOSS_PROGRESSION_REVISION_INVALID")
        if type(initial_rank) is not int or not 1<=initial_rank<=7:
            raise ValueError("BOSS_INITIAL_RANK_INVALID")
        if type(content) is not dict or not content or type(combatant) is not dict:
            raise ValueError("BOSS_BINDING_CONTENT_REQUIRED")
        validate_stat_contract(combatant)  # Typed numeric error; no clamping/conversion.
        body=dict(binding_version=1,identity_id=identity_id,incarnation_id=incarnation_id,
            catalog_version=catalog_version,content_version=content_version,
            progression_revision=progression_revision,initial_rank=initial_rank,
            content=content,combatant=combatant)
        raw=json.dumps(body,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)
        return cls(raw,hashlib.sha256(raw.encode()).hexdigest())

    def read(self):
        if hashlib.sha256(self.canonical_json.encode()).hexdigest()!=self.checksum:
            raise ValueError("BOSS_BINDING_CHECKSUM_MISMATCH")
        return json.loads(self.canonical_json)  # Independent copy, never a live catalog reference.


def validate_catalog_membership(entries, *, initial_release: bool):
    """Structural check only, not B1 content approval or a publisher."""
    if type(initial_release) is not bool or not 1<=len(entries)<=7:
        raise ValueError("BOSS_CATALOG_SIZE_INVALID")
    ids=[row['identity_id'] for row in entries];ranks=[row['initial_rank'] for row in entries]
    if len(set(ids))!=len(ids) or len(set(ranks))!=len(ranks):
        raise ValueError("BOSS_CATALOG_DUPLICATE")
    if any(type(v) is not str or not v.strip() for v in ids) or any(type(v) is not int or not 1<=v<=7 for v in ranks):
        raise ValueError("BOSS_CATALOG_ID_INVALID")
    if initial_release and ranks!=[1]:raise ValueError("BOSS_INITIAL_RELEASE_REQUIRES_RANK_ONE")
