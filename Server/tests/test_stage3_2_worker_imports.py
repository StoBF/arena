"""Compatibility of the lightweight combat checks and public ownership failures."""
from pathlib import Path
import subprocess
import sys


def test_cold_valid_loadout_does_not_boot_http_and_errors_keep_their_type():
    server = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-I", "-c", """
import os, secrets, sys
from types import SimpleNamespace
sys.path.insert(0,sys.argv[1])
os.environ.update(APP_ENV='testing', DATABASE_URL='postgresql+asyncpg://offline@127.0.0.1:1/disabled_test',
                  JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL='', RUN_ALEMBIC_ON_STARTUP='false')
from app.services.battle_execution import worker, database, execution, store
from app.services.physical_loadout import verify_execution_sources
from app.services.combat_v2.profile_binding import check_start, invalid
from app.services.item_eligibility import require_equippable_instance
gear = SimpleNamespace(type='armor', slot_type='helmet', id=2)
copy = SimpleNamespace(stack_qty=1, template_item_id=2)
require_equippable_instance(gear, copy, 'helmet')
assert 'fastapi' not in sys.modules and 'app.services.item_ownership' not in sys.modules
try:
    require_equippable_instance(gear,copy,'weapon')
except Exception as error:
    from app.services.item_ownership import ItemOwnershipError, require_equippable_instance as original
    from fastapi import HTTPException
    assert require_equippable_instance is original
    assert type(error) is ItemOwnershipError and isinstance(error,HTTPException)
    assert error.code=='ITEM_SLOT_INCOMPATIBLE' and error.status_code==422
else:
    raise AssertionError('invalid slot accepted')
try:
    invalid()
except ItemOwnershipError as error:
    assert error.status_code==409 and error.detail['code']=='PROFILE_BINDING_INVALID'
else:
    raise AssertionError('invalid pin accepted')
""", str(server)], cwd=server, capture_output=True, timeout=90)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-950:]
