"""The regression database must match the single source head, not a dated milestone."""
from pathlib import Path
from alembic.config import Config
from alembic.script import ScriptDirectory


def current_source_head():
    server = Path(__file__).resolve().parents[1]
    config = Config(str(server / "alembic.ini"))
    config.set_main_option("script_location", str(server / "migrations"))
    return ScriptDirectory.from_config(config).get_current_head()
