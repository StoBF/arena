"""Build the Windows SCC + Arena source overlay; never copy a developer installation.

Usage: python -B Server/scripts/build_server_transfer.py <empty destination>
       python -B Server/scripts/build_server_transfer.py --verify <clean extraction>

This stage deliberately excludes the separately built interpreter, PostgreSQL and
machine-specific configuration. The compatibility inventory is a *minimum*:
the worker fences the entire app source tree, including dynamically used code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat

ROOT = Path(__file__).resolve().parents[2]
PANEL = "ARENA_SERVER_ONE_LUNCHER"
MANIFEST = "SERVER_FILES_SHA256.json"
SCC_INVENTORY = f"{PANEL}/COMPATIBILITY_FILES.json"
INSTALL = r"""ARENA — оновлення наявної серверної установки Windows

Розпакуйте в окремий каталог, не поверх робочого сервера. Не запускайте дві копії.
Комплект не містить вашої БД, секретів, PostgreSQL, даних гравців чи завантаженої реклами.
Перед оновленням завершіть чергу та бої старою версією: виконавець перевіряє точний
код завдання. Зупиніть API через панель, дочекайтеся зупинки власних виконавців,
закрийте панель. Збережіть резервну копію проєкту, БД та операторських налаштувань.

Папки Server і ARENA_SERVER_ONE_LUNCHER повинні бути поруч (наприклад, у D:\Games).
Перенесіть обидві як одну версію. Не видаляйте наявні каталоги. Не копіюйте поверх
своїх Server\app\.env, Server\app.env, ARENA_ENV_FILE, Server.venv, pgsql, журналів,
погоджень кластера, завантажень і рекламного сховища. Не замінюйте цілком Server\data:
оновлюйте лише поставлені карти data\combat_v2\arenas. Збережіть власний
Server\config\game_config.yaml, якщо його змінено; нові ключі звірте перед запуском.
Для штатного оновлення не змінюйте порт, пароль БД, ключ JWT і шлях до PGDATA.

Для тактичного ШІ нових боїв виберіть ARENA_TACTICAL_POLICY=arena_tactics_v1 у чинній
конфігурації сервера; для повернення до попереднього режиму — legacy. Не змінюйте
зафіксованих завдань. Не вмикайте експериментальне навчання.
Відкрийте ARENA_SERVER_ONE_LUNCHER\start_server.bat і натисніть START один раз.
Перевірте в панелі фактичні БД, порт, сервер та кластер. Не погоджуйте чужий кластер.
SCC виконає підготовку і потрібні міграції. Дочекайтеся «ГОТОВИЙ» і HTTP 200
/health/ready (status=ready, ready=true, code=READY). Попередження про версію або
чужу БД не обходьте. Не видаляйте postmaster.pid. Не запускайте дублікати worker.
Щоденна робота описана в ARENA_SERVER_ONE_LUNCHER\OPERATOR_GUIDE_UK.txt.

SERVER_FILES_SHA256.json описує вихідні файли SCC і backend, не окремий Python
чи локальні дані. Нова порожня машина без встановленого й налаштованого PostgreSQL,
ігрової БД та конфігурації із секретами — не оновлення наявного сервера.
"""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def as_json(mapping: dict) -> bytes:
    return (json.dumps(mapping, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def regular(path: Path) -> None:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"Refusing a linked source or destination: {path}")
    if not stat.S_ISREG(info.st_mode) and not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Not a regular path: {path}")


def walk(root: Path, *, source: bool = False):
    regular(root)
    for folder, dirs, names in os.walk(root, onerror=raise_error):
        if source:
            dirs[:] = [name for name in dirs if not name.startswith(".") and
                       name.casefold() not in {"__pycache__", "tests", "logs", "uploads", "venv", "test-results"}]
        for name in dirs:
            regular(Path(folder, name))
        for name in names:
            item = Path(folder, name)
            regular(item)
            yield item


def raise_error(error):
    raise error


def payload() -> dict[str, bytes]:
    # Named data files only: this must never collect a config secret, a database
    # or existing sponsor uploads next to shipped content.
    paths = {
        SCC_INVENTORY, f"{PANEL}/start_server.bat", f"{PANEL}/OPERATOR_GUIDE_UK.txt",
        f"{PANEL}/scripts/server_control_bootstrap.py",
        f"{PANEL}/scripts/server_control/requirements.txt",
        "Server/alembic.ini", "Server/requirements-dev.lock", "Server/requirements.txt",
        "Server/app/requirements.txt", "Server/config/game_config.yaml",
        "Server/app/database/resources.yaml", "Server/migrations/script.py.mako",
        "Server/scripts/raid_combat_bridge_worker.py", "Server/scripts/raid_lifecycle_worker.py",
        "Server/scripts/raid_reward_outbox_worker.py", "Server/scripts/raid_settlement_worker.py",
        "Server/scripts/run_crafting_worker.py", "Server/scripts/schedule_tournaments.py",
    }
    paths.update(f"Server/data/combat_v2/arenas/{name}.json" for name in (
        "arena_skirmish_v2", "relay_station_v1", "signal_ring_v1", "smoke_open_arena", "vault_warden_lair_v1"))
    for folder, suffixes in (("Server/app", {".py"}), ("Server/migrations", {".py", ".sql"}),
                             (f"{PANEL}/scripts/server_control", {".py"})):
        paths.update(p.relative_to(ROOT).as_posix() for p in walk(ROOT / folder, source=True)
                     if p.suffix in suffixes and not p.name.startswith("."))
    from_controls = json.loads((ROOT / SCC_INVENTORY).read_text(encoding="utf-8-sig"))
    for name in from_controls:
        # Restrict the manifest to public, shipped ad-console resources.
        if name.startswith("Server/app/sponsor_assets/") and Path(name).suffix in {".js", ".css", ".html", ".png", ".json"}:
            paths.add(name)

    result = {}
    for name in sorted(paths):
        path = ROOT / name
        if path.resolve() != path or not path.is_relative_to(ROOT) or ".." in Path(name).parts:
            raise ValueError(f"Unexpected source path: {name}")
        regular(path)
        data = path.read_bytes()
        if path.suffix == ".py":
            compile(data, name, "exec", dont_inherit=True)
        if path.suffix == ".json":
            parsed = json.loads(data)
            if name.startswith("Server/data/") and parsed.get("arena_id") != path.stem:
                raise ValueError(f"Unexpected arena id: {name}")
        result[name] = data
    for name, expected in from_controls.items():
        if name == SCC_INVENTORY and expected is None:
            continue
        if name not in result or digest(result[name]) != expected:
            raise ValueError(f"Missing or outdated SCC inventory entry: {name}")
    required = {k for k in result if k.startswith((PANEL + "/scripts/", "Server/migrations/versions/"))}
    if not required.issubset(from_controls):
        raise ValueError(f"Incomplete SCC inventory: {sorted(required - from_controls.keys())}")
    result[f"{PANEL}/PACKAGE_SHA256.json"] = as_json(
        {name[len(PANEL) + 1:]: digest(data) for name, data in result.items() if name.startswith(PANEL + "/")})
    result["INSTALL_SERVER_UK.txt"] = INSTALL.encode("utf-8-sig")
    result[MANIFEST] = as_json({name: digest(data) for name, data in result.items()})
    return result


def build(destination: Path, *, verify: bool = False) -> dict:
    destination = destination.absolute()
    if not verify:
        destination.mkdir(parents=True, exist_ok=True)
        regular(destination)
        if any(destination.iterdir()):
            raise ValueError("Choose a new empty staging directory, not an existing installation.")
    files = payload()
    if not verify:
        for name, data in files.items():
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
    actual = {p.relative_to(destination).as_posix() for p in walk(destination)}
    if actual != files.keys():
        raise ValueError(f"Unexpected/missing transfer files: {sorted(actual ^ files.keys())}")
    for name, data in files.items():
        if (destination / name).read_bytes() != data:
            raise ValueError(f"Incorrect bytes in staged file: {name}")
    return {"files": len(files), "bytes": sum(map(len, files.values())), "sha256": digest(files[MANIFEST]),
            "manifest": MANIFEST, "status": "verified"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--verify", action="store_true", help="Verify a clean source stage without writing.")
    args = parser.parse_args()
    print(json.dumps(build(args.destination, verify=args.verify)))
