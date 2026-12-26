"""Opt-in SCC QA observer for the two real checks, never the API or installation.
Prepend this directory to PYTHONPATH and set SCC_QA_TRACE_DIR to an existing
private, empty run directory with an .scc-qa-trace marker. Use only in a
test child. No imports of app, drivers, json or psutil.
The observer uses no stdout/stderr. Numeric times and cumulative costs are ns.
"""
import os
import sys
import time

_FIRST = time.perf_counter_ns()
_WALL = time.time_ns()


def _install(kind, dest):
    import _thread
    import atexit
    import importlib._bootstrap as boot
    import importlib._bootstrap_external as ext

    directory = os.path.normcase(os.path.abspath(os.path.dirname(__file__)))
    dest = os.path.normcase(os.path.realpath(dest))
    if not os.path.isfile(os.path.join(dest, ".scc-qa-trace")):
        return
    # Undo the opt-in parent injection *before* handing the private environment
    # back to the controller. Never persist or enumerate any environment values.
    os.environ.pop("SCC_QA_TRACE_DIR", None)
    sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p)) != directory]
    head, sep, rest = os.getenv("PYTHONPATH", "").partition(os.pathsep)
    if os.path.normcase(os.path.abspath(head)) == directory:
        if sep:
            os.environ["PYTHONPATH"] = rest
        else:
            os.environ.pop("PYTHONPATH", None)
    pid, ppid = os.getpid(), os.getppid()
    fd = os.open(os.path.join(dest, f"child-{pid}-{_WALL}.jsonl"),
                 os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    clock = time.perf_counter_ns
    main = _thread.get_ident()
    writer = _thread.allocate_lock()
    counts = {}
    modules = set()
    seen = set()
    slow = []
    limit = 0
    stopped = False

    def token(s):
        # Only symbolic names from code, never filesystem paths, messages or args.
        return (s[:100] if isinstance(s, str) and s.isascii()
                and all(c.isalnum() or c in "_-.<>" for c in s) else "other")

    def pack(v):
        # Avoid pulling in json and its dependencies before the real CLI does.
        if isinstance(v, str):
            return '"' + token(v) + '"'
        if isinstance(v, dict):
            return "{" + ",".join(pack(k)+":"+pack(x) for k,x in v.items()) + "}"
        if isinstance(v, (list, tuple)):
            return "[" + ",".join(map(pack, v)) + "]"
        return str(int(v))

    def emit(event, **fields):
        nonlocal limit
        with writer:
            if stopped or (limit >= 720 and event != "atexit"):
                return
            limit += 1
            try:
                line = pack(dict(event=event, kind=kind, pid=pid, ppid=ppid, seq=limit,
                    mono_ns=clock(), utc_ns=time.time_ns(), cpu_ns=time.process_time_ns(), **fields))
                os.write(fd, (line + "\n").encode("ascii"))
            except Exception:
                # A failure to write QA detail never changes the real check result.
                pass

    def paths():
        items = [os.path.normcase(os.path.abspath(p)) for p in sys.path if isinstance(p,str)]
        return dict(n=len(items), duplicates=len(items)-len(set(items)),
            unc=sum(p.startswith("\\\\") for p in items),
            sites=sum("site-packages" in p for p in items), cwd=int(os.path.normcase(os.getcwd()) in items),
            backend=sum(p.endswith("\\server") for p in items), scripts=sum(p.endswith("\\scripts") for p in items))

    emit("python", first_mono_ns=_FIRST, first_utc_ns=_WALL, utf8=sys.flags.utf8_mode,
         no_write=sys.dont_write_bytecode, venv=sys.prefix != sys.base_prefix, paths=paths())
    metrics = ("stat", "pyc", "source", "directory", "decode", "compile", "lock", "find_spec")
    for metric in metrics:
        counts[metric] = [0,0,0,0,0]  # calls, total ns, max ns, errors, bytes

    def track(owner, method, label):
        original = getattr(owner, method)
        def timed(*args, **kw):
            started = clock()
            ok = False
            try:
                value = original(*args, **kw)
                ok = True
                return value
            finally:
                elapsed = clock() - started
                bucket = label
                if label == "read":
                    bucket = "pyc" if str(args[-1]).endswith(".pyc") else "source"
                data = counts[bucket]
                data[0] += 1
                data[1] += elapsed
                data[2] = max(data[2], elapsed)
                data[3] += not ok
                if ok and label == "read":
                    data[4] += len(value)
                if elapsed >= 150_000_000:
                    emit("slow_op", op=bucket, duration_ns=elapsed, ok=ok)
        setattr(owner, method, timed)

    def finish():
        nonlocal stopped
        emit("atexit", counts=counts, distinct=len(modules), paths=paths(),
             slowest_inclusive=sorted(slow, reverse=True)[:20])
        with writer:
            stopped = True
            os.close(fd)
    atexit.register(finish)
    important = {"app.main", "app.core.config", "app.database.session", "app.routers",
        "app.routers.auth", "app.routers.hero", "app.routers.battle_rooms",
        "app.routers.sponsorship", "server_control.backend_contract", "server_control.runtime",
        "asyncio", "importlib.metadata", "dotenv", "greenlet", "sqlalchemy.ext.asyncio",
        "sqlalchemy", "alembic", "psycopg2", "fastapi", "uvicorn", "psutil", "yaml",
        "jose", "passlib", "faker", "redis", "multipart", "email_validator", "asyncpg",
        "sqlalchemy.dialects.postgresql.asyncpg", "pydantic", "pydantic_core", "starlette"}
    original_import = boot._find_and_load
    def load(name, *args, **kw):
        report = name in important and name not in seen
        if report:
            seen.add(name)
            emit("import_begin", module=name, paths=paths())
        start = clock()
        ok = False
        try:
            mod = original_import(name, *args, **kw)
            ok = True
            return mod
        finally:
            elapsed = clock() - start
            if ok and len(modules)<10000:
                modules.add(name)
            if elapsed >= 100_000_000 and len(slow)<500:
                slow.append((elapsed, name))
            if report:
                emit("import_end", module=name, duration_ns=elapsed, ok=ok)
    # PEP 669 local events target just a few functions, not a global profiler.
    # Function identifiers and line numbers only: never copy a frame's locals.
    def monitor():
        mon = sys.monitoring
        tool = next(i for i in (3,4,0,1,2,5) if mon.get_tool(i) is None)
        mon.use_tool_id(tool, "SCC_QA")
        watched = {}
        def on_line(code, number):
            if number in watched[code][1]:
                emit("line", phase=watched[code][0], line=number)
        def on_start(code, offset):
            emit("phase_begin", phase=watched[code][0])
        def on_return(code, offset, value):
            emit("phase_end", phase=watched[code][0])
        mon.register_callback(tool, mon.events.LINE, on_line)
        mon.register_callback(tool, mon.events.PY_START, on_start)
        mon.register_callback(tool, mon.events.PY_RETURN, on_return)
        targets = {
            "/server_control/runner.py": {"<module>": (4,16,19,124), "main": (29,67,68,69,75,79)},
            "/server_control/dependencies.py": {"<module>": (10,26,314), "main": (308,310),
                "inspect_runtime": (90,101,104,108,110,111,112,114,142), "check": ()},
            "/server_control/backend_contract.py": {"read_backend_configuration": (), "audit_backend_capabilities": ()},
            "/app/main.py": {"<module>": (8,13,20,29,31,32,38,42,59,72,74,336,632,640)},
            "/dialects/postgresql/asyncpg.py": {"import_dbapi": ()},
        }
        def configure(code, label, funcs):
            if code.co_name in funcs:
                points = funcs[code.co_name]
                watched[code] = (label+"."+code.co_name, points)
                flags = mon.events.PY_START | mon.events.PY_RETURN
                if points:
                    flags |= mon.events.LINE
                mon.set_local_events(tool, code, flags)
            for x in code.co_consts:
                if isinstance(x, type(code)):
                    configure(x,label,funcs)
        def audit(event, args):
            if event == "exec":
                try:
                    code = args[0]
                    file = code.co_filename.replace("\\", "/").lower()
                    for path, funcs in targets.items():
                        if file.endswith(path):
                            configure(code, path.rsplit("/",1)[1][:-3], funcs)
                            break
                except Exception:
                    emit("monitor_error")
        sys.addaudithook(audit)
    try:
        monitor()
    except Exception:
        emit("monitor_unavailable")

    # Read-only wrappers retain the original exceptions including failed .pyc probes.
    for owner, name, key in (
        (ext, "_path_stat", "stat"), (ext.SourceFileLoader, "get_data", "read"),
        (ext.SourceFileLoader, "source_to_code", "compile"), (ext, "_compile_bytecode", "decode"),
        (ext.FileFinder, "_fill_cache", "directory"), (boot, "_find_spec", "find_spec"),
        (boot._ModuleLock, "acquire", "lock")):
        if hasattr(owner, name):
            track(owner, name, key)
    boot._find_and_load = load
    def sample():
        while not stopped:
            time.sleep(.5)
            if stopped:
                return
            try:
                stack = []
                frame = sys._current_frames().get(main)
                while frame is not None and len(stack)<12:
                    stack.append((frame.f_globals.get("__name__","other"), frame.f_code.co_name, frame.f_lineno or 0))
                    frame = frame.f_back
                del frame
                emit("progress", counts=counts, distinct=len(modules), stack=stack)
            except Exception:
                emit("sample_error")
                return
    emit("armed", search=paths())
    _thread.start_new_thread(sample, ())


_target = os.getenv("SCC_QA_TRACE_DIR")
_script = os.path.basename(sys.argv[0]).lower() if sys.argv else ""
if _target and os.path.isabs(_target):
    if _script == "runner.py" and "--check-imports" in sys.argv:
        _install("imports", _target)
    elif _script == "dependencies.py" and "--inspect" in sys.argv:
        _install("dependencies", _target)
