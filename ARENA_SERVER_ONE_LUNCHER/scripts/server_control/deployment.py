"""The complete cumulative Control Center source replacement inventory.

Hashes prove which files an acceptance overlay copied. They are never a runtime
admission gate and never authorize overwriting environment, data, PostgreSQL,
venvs, uploads, operator configuration or unrelated gameplay source.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import re


INVENTORY_FILE = "COMPATIBILITY_FILES.json"
LAUNCHER_PREFIX = "ARENA_SERVER_ONE_LUNCHER/"
SERVER_PREFIX = "Server/"
CONTROL_FILES = (
    "app/main.py", "app/core/config.py", "app/core/log_config.py", "app/core/log_redaction.py",
    "app/database/session.py", "app/routers/control_center.py", "app/routers/health.py", "app/schemas/health.py",
    "app/services/connection_presence.py", "app/services/session_registry.py", "app/services/schema_version.py",
    "app/services/control_center_startup.py", "app/services/control_center_prepare.py", "app/utils/jwt.py",
    "app/services/service_delivery.py", "app/services/fatal_cases.py",
    # The opt-in content publisher is not imported by the HTTP application.
    # Keep it and its pinned source definitions in the same copy inventory.
    "app/services/mvp_pulse_catalogue.py",
    "app/services/battle_execution/training_compute.py",
    "app/services/battle_execution/training_worker.py",
    # Separate worker imports and the retired direct PvP adapter must also
    # replace the old installation's writers, even when no router imports them.
    "app/services/pvp.py", "app/services/battle_execution/raid_admission.py",
    "app/services/raid_combat_bridge.py", "app/services/raid_reward_effects.py",
    "app/services/raid_settlement_worker.py", "scripts/raid_settlement_worker.py",
    "scripts/raid_reward_outbox_worker.py",
    "alembic.ini", "requirements.txt", "requirements-dev.lock", "app/requirements.txt",
)
BUNDLED_RESOURCE_FILES = (
    "app/sponsor_assets/admin.html", "app/sponsor_assets/admin.js", "app/sponsor_assets/admin.css",
    "app/sponsor_assets/catalog.json", "app/sponsor_assets/forgeworks.png", "app/sponsor_assets/nova_circuit.png",
    "app/sponsor_assets/restwell.png", "app/sponsor_assets/arena_guides/relay_station_v1.png",
    "app/sponsor_assets/arena_guides/signal_ring_v1.png", "app/sponsor_assets/arena_guides/vault_warden_lair_v1.png",
)
_EXCLUDED_SOURCE_PARTS = frozenset({"tests", "test-results", "uploads", "data", "logs", "runtime",
                                    "__pycache__", ".venv", "venv"})


def _production_python(backend, path):
    """Only source inside the selected backend's production Python roots."""
    path = Path(path)
    try:
        relative = path.resolve().relative_to(backend)
    except ValueError:
        return False
    return (path.is_file() and path.suffix == ".py" and relative.parts[0] in {"app", "migrations"}
            and not any(part.casefold() in _EXCLUDED_SOURCE_PARTS or part.startswith(".") for part in relative.parts))


def _module_paths(backend, name):
    if not isinstance(name, str) or not re.fullmatch(r"(?:app|migrations)(?:\.[A-Za-z_]\w*)*", name):
        return []
    parts = name.split(".")
    paths = [backend.joinpath(*parts[:length], "__init__.py") for length in range(1, len(parts))]
    # Python selects a regular package before a same-named source module.
    package = backend.joinpath(*parts, "__init__.py")
    paths.append(package if package.is_file() else backend.joinpath(*parts).with_suffix(".py"))
    return [path for path in paths if _production_python(backend, path)]


def _literal_strings(node, assignments, seen=()):
    """Resolve literal import names and simple lazy-export maps, without eval."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name) and node.id not in seen:
        return set().union(*(_literal_strings(value, assignments, (*seen, node.id))
                             for value in assignments.get(node.id, ())))
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return set().union(*(_literal_strings(value, assignments, seen) for value in node.elts))
    if isinstance(node, ast.Dict):
        return set().union(*(_literal_strings(value, assignments, seen) for value in node.values))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
        return _literal_strings(node.func.value, assignments, seen)
    return set()


def _import_names(tree, module, package):
    """Yield local imports in all scopes, including literal dynamic imports."""
    assignments = {}
    functions, importlibs = {"__import__"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.setdefault(target.id, []).append(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            assignments.setdefault(node.target.id, []).append(node.value)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "importlib":
                    importlibs.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "importlib":
            functions.update(alias.asname or alias.name for alias in node.names if alias.name == "import_module")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                try:
                    base = importlib.util.resolve_name("." * node.level + base, package)
                except (ImportError, ValueError):
                    continue
            yield base
            yield from (base + "." + alias.name for alias in node.names if alias.name != "*")
        elif isinstance(node, ast.Call) and node.args:
            function = node.func
            dynamic = (isinstance(function, ast.Name) and function.id in functions
                       or isinstance(function, ast.Attribute) and function.attr == "import_module"
                       and isinstance(function.value, ast.Name) and function.value.id in importlibs)
            if dynamic:
                for name in _literal_strings(node.args[0], assignments):
                    if name.startswith("."):
                        packages = {package}
                        if len(node.args) > 1:
                            packages = {module} if isinstance(node.args[1], ast.Name) and node.args[1].id == "__name__" else _literal_strings(node.args[1], assignments)
                        for selected in packages:
                            try:
                                yield importlib.util.resolve_name(name, selected)
                            except (ImportError, ValueError):
                                pass
                    else:
                        yield name
    # The worker bootstrap is maintained Python source in a literal passed to
    # python -c. Parse assigned source literals too, never execute their bytes.
    for values in assignments.values():
        for value in values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str) and "\n" in value.value:
                try:
                    embedded = ast.parse(value.value)
                except SyntaxError:
                    continue
                yield from _import_names(embedded, module, package)


def local_python_dependency_closure(backend_root, seeds):
    """Static copy closure, with no imports, compatibility or startup authority.

    Include reachable production modules and their package initializers. Function
    bodies count: Alembic upgrade imports and background workers are needed after
    admission too. Operator configuration, databases and unrelated source are
    outside this closure.
    """
    backend = Path(backend_root).resolve()
    pending = [Path(path) for path in seeds if _production_python(backend, path)]
    found = set()
    while pending:
        path = pending.pop()
        if path in found:
            continue
        found.add(path)
        relative = path.relative_to(backend)
        parts = relative.with_suffix("").parts
        module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        package = module if parts[-1] == "__init__" else module.rpartition(".")[0]
        # Seeds need parent initializers just as discovered import targets do.
        pending.extend(candidate for candidate in _module_paths(backend, module) if candidate not in found)
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for name in _import_names(tree, module, package):
            pending.extend(candidate for candidate in _module_paths(backend, name) if candidate not in found)
    return sorted(found)


def replacement_files(launcher_root, backend_root):
    """Return the explicitly scoped production files, with no user data."""
    launcher, backend = Path(launcher_root).resolve(), Path(backend_root).resolve()
    launcher_paths = [launcher / "start_server.bat", launcher / "scripts/server_control_bootstrap.py",
                      launcher / "scripts/server_control/requirements.txt", launcher / INVENTORY_FILE]
    launcher_paths += list((launcher / "scripts/server_control").glob("*.py"))
    backend_paths = [backend / relative for relative in CONTROL_FILES]
    # Include every revision and immutable SQL bootstrap from the installed
    # graph, never a hard-coded 0053/0057 subset or generated migration cache.
    backend_paths += [path for path in (backend / "migrations").rglob("*")
                      if path.is_file() and path.suffix in {".py", ".sql"} and "__pycache__" not in path.parts]
    backend_paths += list((backend / "app/services").glob("control_center*.py"))
    backend_paths += local_python_dependency_closure(backend, backend_paths)
    backend_paths += [backend / relative for relative in BUNDLED_RESOURCE_FILES if (backend / relative).is_file()]
    result = {LAUNCHER_PREFIX + path.relative_to(launcher).as_posix(): path for path in launcher_paths}
    result.update({SERVER_PREFIX + path.relative_to(backend).as_posix(): path for path in backend_paths})
    return dict(sorted(result.items()))


def inventory(launcher_root, backend_root):
    values = {}
    for relative, path in replacement_files(launcher_root, backend_root).items():
        # A JSON document cannot contain its own SHA-256. It is included in the
        # copy list, while the caller records the document hash independently.
        values[relative] = None if relative == LAUNCHER_PREFIX + INVENTORY_FILE else hashlib.sha256(path.read_bytes()).hexdigest()
    return values


def required_server_paths():
    """Installed inventory supplies the full list even for a missing helper."""
    launcher = Path(__file__).resolve().parents[2]
    path = launcher / INVENTORY_FILE
    paths = set(CONTROL_FILES)
    if path.is_file():
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                for name in value:
                    if not isinstance(name, str) or not name.startswith(SERVER_PREFIX):
                        continue
                    relative = Path(name[len(SERVER_PREFIX):])
                    if not relative.is_absolute() and ".." not in relative.parts:
                        paths.add(relative.as_posix())
        except (OSError, ValueError):
            # Semantic source contracts remain authoritative. A corrupt or old
            # copy list cannot authorize a different server or hash gate.
            pass
    return sorted(paths)


def missing_server_files(backend_root):
    backend = Path(backend_root).resolve()
    return [relative for relative in required_server_paths() if not (backend / relative).is_file()]


def required_copy_list():
    """Public complete individual-file list; no credentials or file contents."""
    launcher = Path(__file__).resolve().parents[2]
    path = launcher / INVENTORY_FILE
    if path.is_file():
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return sorted(name for name in value if isinstance(name, str))
        except (OSError, ValueError):
            pass
    return [SERVER_PREFIX + relative for relative in sorted(CONTROL_FILES)]
