"""Generate a fresh unequipped lesson subject using the real empty-catalog application."""
import asyncio, json, os, sys, time
from uuid import uuid4
from pg import run,target,OUT,SERVER,fixture as f
label=sys.argv[1]
assert label=='cohort'
name=target(label)
run(label,'inspect',[])
os.environ.update(f.env(name))
sys.path.insert(0,str(SERVER))
from app.database.session import AsyncSessionLocal
from app.services.combat_v2.hero_profile import preview_snapshot, PVP_LEGACY
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.services.auth import AuthService
from app.services.hero import HeroService
from app.schemas.hero import HeroGenerateRequest
from sqlalchemy import text

import hashlib
async def main():
    path=OUT/'experiment-heroes.json'
    assert not path.exists()
    async with AsyncSessionLocal() as db:
        assert (await db.execute(text("select current_database(),current_user,inet_server_port()"))).one()==(name,f.ROLE,f.PORT)
        assert not await db.scalar(text("select (select count(*) from skills_catalog)+(select count(*) from items)"))
        assert await db.scalar(text("select version_num from alembic_version"))=='0062_dodge_lesson'
        assert not await db.scalar(text("select count(*) from heroes"))
    result=[]
    for i in range(24):
        async with AsyncSessionLocal() as db:
            nick="QA"+uuid4().hex[:10]
            user=await AuthService(db).create_user(nick+"@example.com",nick,uuid4().hex)
            uid=user.id
            await db.rollback()
            hero=await HeroService(db).generate_and_store(uid,HeroGenerateRequest(boost_amount=0,locale="uk"),operation_id=uuid4())
            await db.commit()
            obj=(await CombatSnapshotBuilder(db)._load_roster_heroes([hero.id]))[hero.id]
            snap=preview_snapshot(obj,PVP_LEGACY).model_dump(mode="json")
            assert not snap["skills"] and not obj.equipment_items
            result.append(snap)
            print('admitted',i,uid,hero.id,flush=True)
            if i==3:(OUT/'pilot-inputs.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
    path.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
    print(path,hashlib.sha256(path.read_bytes()).hexdigest())
asyncio.run(main())
