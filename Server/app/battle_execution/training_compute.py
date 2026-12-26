"""Private CPU-only process for a single dispatcher, not a simulator or DB owner.

The parent sends one committed block at a time. No application module is
imported until the parent has assigned the child to its native process groups.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import time

MAX_FRAME = 4 * 1024 * 1024


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _isolate():
    # The kernel imports shared settings. Test mode is the existing config
    # path which ignores the installation's .env. No live URL or JWT enters
    # this process; never create a database connection or emit a notification.
    import secrets
    import tempfile
    server = Path(__file__).resolve().parents[3]
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(server))
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
                      JWT_SECRET_KEY=secrets.token_hex(32))
    tempfile.tempdir = str(server)

    def guard(event, args):
        if event == "open":
            path, mode, flags = args
            if path != os.devnull and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT |
                                                 os.O_TRUNC | os.O_APPEND):
                raise PermissionError("Practice CPU worker cannot write files")
        elif event == "os.mkdir" and not Path(args[0]).is_dir():
            raise PermissionError("Practice CPU worker cannot create directories")
        elif event in ("socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo",
                       "subprocess.Popen", "os.system", "sqlite3.connect", "os.remove", "os.rename",
                       "os.rmdir", "os.truncate"):
            raise PermissionError("Unavailable in practice CPU worker")
    sys.addaudithook(guard)

    # SQLAlchemy may be present via shared combat types. A programming error
    # must fail before even acquiring a connection, not after a possible write.
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    from sqlalchemy.pool import Pool
    from sqlalchemy.orm import Session

    def deny(*args, **kwargs):
        raise PermissionError("Practice CPU worker cannot execute SQL")

    for cls, hook in ((Engine, "before_cursor_execute"), (Pool, "checkout"),
                      (Session, "before_flush"), (Session, "before_commit")):
        event.listen(cls, hook, deny)


def compute(request):
    from app.services.combat_v2.dodge_learning import run_block
    payload = request["input"]
    return run_block(payload["snapshot"], request["hero_id"], payload["protocol"],
                     request["continuation"])


def main():
    wire = sys.stdout.buffer
    sys.stdout = sys.stderr  # library logs are never protocol messages
    isolated = False
    while True:
        line = sys.stdin.buffer.readline(MAX_FRAME + 1)
        if not line:
            return 0
        if not line.endswith(b"\n") or len(line) > MAX_FRAME:
            return 2
        started = time.process_time()
        expected = None
        try:
            request = json.loads(line)
            if not isolated and request == {"prepare": 1}:
                # Import only while the supervisor owns a practice slot, but
                # before receiving a trainee, continuation or scenario seed.
                # A ready battle can reclaim this *cold* slot at any time.
                begin = time.monotonic()
                _isolate()
                from app.services.combat_v2 import dodge_learning, hero_profile, simulation_kernel
                isolated = True
                wire.write(canonical({"prepared":1,"imports_s":time.monotonic()-begin,
                                      "cpu_s":time.process_time()-started}) + b"\n")
                wire.flush()
                continue
            expected = request.pop("input_digest")
            if expected != digest(request):
                return 3
            if not isolated:
                raise ValueError("Unprepared practice worker")
            compute_start = time.monotonic()
            result = compute(request)
            compute_s = time.monotonic() - compute_start
            reply = canonical({"input_digest": expected, "output_digest": digest(result),
                               "result": result, "cpu_s": time.process_time() - started,
                               "compute_s":compute_s})
            if len(reply) + 1 > MAX_FRAME:
                raise ValueError("Block result exceeds frame budget")
        except Exception as error:
            reply = canonical({"input_digest": expected, "error": type(error).__name__})
        wire.write(reply + b"\n")
        wire.flush()


if __name__ == "__main__":
    raise SystemExit(main())
