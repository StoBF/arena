---
description: Preserve server-only packaging, retained database ownership, and evidence boundaries.
applyTo: 'ARENA_SERVER_ONE_LUNCHER/**,Server/app/services/control_center*.py,Server/migrations/env.py,Server/app/main.py'
---

Server operators have no game checkout or Godot installation. Keep the desktop console and its package free of project discovery, client configuration editors, and client update payloads; the advertising entry opens the existing authenticated `/sponsorship/admin` at the effective API address.

The supported ordinary START/RESTART/autostart path prepares the installed backend before launching its API. Authenticate to the same configured database, derive the required revision and forward path from its installed Alembic graph, and serialize backup/upgrade/fresh verification with a database advisory lock. A valid older schema (for example 0053→0057) requires an automatic full SQL backup outside PGDATA and a transactional upgrade during the same START; rejecting that schema is not successful acceptance. Current schemas skip backup and migration. Unknown/newer/divergent or populated unversioned schemas fail closed without replacement or stamping. FastAPI managed lifespan validates the prepared schema read-only; standalone startup keeps its existing setting policy.

Keep TCP connectivity, PostgreSQL protocol acceptance, authenticated database identity, configured API readiness, and process ownership distinct; a live PostgreSQL port may legitimately override `postgresql.conf`, but reuse requires exact binary/data/PID/listener identity.

Never package or overwrite retained `.env`, PostgreSQL data, uploaded advertisements, cluster approval receipts, or logs. Verify the final archive by extracting into a new path containing spaces, checking its manifest and runtime, and exercising the actual BAT chain; distinguish Qt fixtures and isolated database tests from physical laptop or real mouse evidence.

An in-place repair does not require or authorize generating archives. Test the existing BAT→bootstrap→Qt→ControlRuntime path against explicitly disposable data; keep historical reports immutable and state which checks actually ran on the target laptop. A STOP during preparation suppresses the pending API launch and waits for a safe transaction boundary rather than killing a migration process.

## Learnings

Resolve supported API-port aliases by source first: explicit process `PORT`/`APP_PORT`, then dotenv aliases, then the default. For example, process `APP_PORT=9090` must not be hidden by dotenv `PORT=8081`; diagnostics must name the source actually used. Invalid explicit values fail with a bounded Ukrainian cause/action and never echo the raw input.

Discovery failure is an operator state, not just an exception: preserve all checks in logs/export, show the first actionable blocker, and settle the GUI status instead of leaving it at starting. A harness port such as `49381` or a pre-GUI disposable `pg_ctl` preparation failure does not establish the target installation's port or failure.

On Windows, PostgreSQL's read-only configuration exception for an administrator token requires `-C` to be the first argument: use `postgres.exe -C data_directory -D <data>` and `postgres.exe -C port -D <data>`, including service-directory probes. `-D <data> -C ...` can trigger the administrator startup refusal; never work around it by weakening privileges or replacing `pg_ctl` with a direct daemon launch. Record the actual Windows token separately from whether an agent command ran outside its sandbox.

The Qt panel's Python and the installed backend's Python have separate roles. A bundled GUI runtime may supply Qt while START still selects the installed backend environment (including the `Server.venv` layout); a broken selected backend must remain an actionable failure rather than silently switching interpreter or database.

Windows `pg_ctl` descendants may inherit stdout/stderr handles after `pg_ctl` exits. Capture bounded helper output in private temporary files rather than waiting for PIPE EOF from the long-lived postmaster/CMD tree. Keep process timeout, output redaction, and cluster ownership guards; never treat an output-capture timeout as permission for a second launch.

A Windows venv executable may be a redirector parent of the actual Python process. Correlate selected interpreter, parent/child creation identities, exact runner argv/cwd, authenticated Arena monitor PID, and listener owner before counting APIs. Two matching command lines alone do not prove duplicate APIs. For BAT acceptance from a path with spaces, test the actual CMD quoting with a harmless BAT first; `subprocess.list2cmdline` escaping inside `cmd /c` can prevent the BAT from executing at all.
