"""Verified-byte bootstrap for an isolated worker, before any application import.

The parent launch code and explicit Python dependency setup are trusted runtime
boundaries. The private pipe carries the immutable source manifest; it is not
read from an untrusted path or a process-global cached deployment hash.
"""

BOOTSTRAP = r'''
import hashlib
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import sys
import threading
import time

_startup_timing = []

def _timing_begin():
    try:
        return (time.perf_counter_ns(), time.process_time_ns(), time.thread_time_ns(), threading.get_ident())
    except Exception:
        return None

def _timing_end(phase, began):
    try:
        ended = _timing_begin()
        if began is not None and ended is not None and len(_startup_timing) < 16:
            _startup_timing.append({"phase": phase, "start": began, "end": ended})
    except Exception:
        pass

def reject(detail):
    raise RuntimeError("EXECUTION_SOURCE_MISMATCH: " + detail)

if len(sys.argv) < 2 or not os.path.isabs(sys.argv[1]):
    reject("absolute application root required")
root = Path(sys.argv[1]).absolute()
_began = _timing_begin()
line = sys.stdin.readline(16 * 1024 * 1024 + 1)
if len(line) > 16 * 1024 * 1024:
    reject("private launch configuration budget")
config = json.loads(line)
_timing_end("bootstrap_private_input", _began)
identity = config.get("source_identity")
if type(identity) is not dict or type(identity.get("files")) is not dict:
    reject("source manifest required")
files = identity["files"]
if not files:
    reject("empty source manifest")
for name, digest in files.items():
    if (type(name) is not str or type(digest) is not str or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)):
        reject("invalid source manifest entry")
    path = PurePosixPath(name)
    if (path.is_absolute() or str(path) != name or "\\" in name
            or path.suffix not in {".py", ".json"}
            or any(part in {".", "..", "__pycache__"} or part.startswith(".") for part in path.parts)
            or ":" in name):
        reject("invalid source manifest path")
if any(name == "app" or name.startswith("app.") for name in sys.modules):
    reject("application imported before source fence")

guard_name = "services/battle_execution/source_fence.py"
guard_path = root.joinpath(*guard_name.split("/"))
_began = _timing_begin()
guard_bytes = guard_path.read_bytes()
if hashlib.sha256(guard_bytes).hexdigest() != files.get(guard_name):
    reject("source fence module bytes")
guard_namespace = {"__name__": "_arena_verified_source_fence", "__file__": str(guard_path),
                   "__package__": None, "__builtins__": __builtins__}
exec(compile(guard_bytes, str(guard_path), "exec", dont_inherit=True), guard_namespace)
fence = guard_namespace["SourceFence"](root=root)
_timing_end("bootstrap_guard_module", _began)

class VerifiedApplicationLoader(importlib.abc.Loader):
    def __init__(self, relative):
        self.relative = relative

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        path = root.joinpath(*self.relative.split("/"))
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != files[self.relative]:
            reject("application import bytes: " + self.relative)
        # Never consult timestamp/hash pyc files or invoke an unverified source
        # loader. The path is used only for traceback/source-location metadata.
        code = compile(data, str(path), "exec", dont_inherit=True)
        exec(code, module.__dict__)

class VerifiedApplicationFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname != "app" and not fullname.startswith("app."):
            return None
        parts = fullname.split(".")
        if any(not part.isidentifier() for part in parts):
            reject("invalid application module name")
        relative = "/".join(parts[1:])
        package = (relative + "/" if relative else "") + "__init__.py"
        source = relative + ".py"
        if package in files:
            location = root.joinpath(*package.split("/"))
            return importlib.util.spec_from_file_location(fullname, location,
                loader=VerifiedApplicationLoader(package), submodule_search_locations=[str(location.parent)])
        if relative and source in files:
            location = root.joinpath(*source.split("/"))
            return importlib.util.spec_from_file_location(fullname, location,
                loader=VerifiedApplicationLoader(source))
        prefix = relative + "/" if relative else ""
        if any(name.startswith(prefix) for name in files):
            # A namespace is permitted only for actual manifest descendants.
            # Every subsequent app.* import still passes through this finder.
            spec = importlib.machinery.ModuleSpec(fullname, loader=None, is_package=True)
            spec.submodule_search_locations = [str(root.joinpath(*relative.split("/"))) if relative else str(root)]
            return spec
        reject("undeclared application module: " + fullname)

try:
    _began = _timing_begin()
    fence.acquire()
    _timing_end("bootstrap_fence", _began)
    _began = _timing_begin()
    actual = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if (path.is_file() and path.suffix in {".py", ".json"}
                and not any(part.startswith(".") or part == "__pycache__" for part in relative.parts)):
            actual[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    fence.verify_inventory()
    if actual != files:
        reject("installed application inventory differs")
    _timing_end("bootstrap_inventory", _began)
    sys.meta_path.insert(0, VerifiedApplicationFinder())
    _began = _timing_begin()
    worker = importlib.import_module("app.services.battle_execution.worker")
    _timing_end("bootstrap_worker_import", _began)
    fence.verify_inventory()
    # Private observations only: not part of input identity, an artifact,
    # authorization, public status, or a replacement for any source check.
    sys._arena_execution_startup_timing = _startup_timing
    result = worker.main(config=config)
    fence.verify_inventory()
finally:
    fence.close()
raise SystemExit(result)
'''
