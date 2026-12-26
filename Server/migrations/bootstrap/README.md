# Frozen PostgreSQL bootstrap floor

Revision `0001` historically created the *current* ORM metadata, including tables
introduced in revisions after its nominal date. Adding `Bid.reserved_amount`
to the ORM consequently made an empty `alembic upgrade head` fail in `0029`
(SQLSTATE 42701); item metadata and M0 healing would cause further collisions.
The FastAPI PostgreSQL startup helper does **not** call ORM `create_all()`.

`0001_postgresql.sql` freezes the compatible legacy bootstrap floor. It is schema
only, with no rows, owners, grants, credentials, psql commands or session settings.
It is intentionally **not** a reconstruction of March 22's 51-table schema:
later application tables (notably lobby tables) were introduced through the old
dynamic bootstrap and have no complete independent creation migration. Freezing
only that original Git commit would omit supported tables and constraints.

Provenance: the R0 SELECT/schema-only inspection of the existing `0034` database,
retained at `artifacts/canon-reconciliation/evidence/local-schema-only.sql`.
On an empty isolated restored copy, the original `0029` downgrade operations
removed only `0029`'s objects: four auction journal/reservation/outbox tables,
two bid columns, six auction columns and their associated indexes/checks.
No bid table or bid row was dropped. The schema-only output was frozen here.
`0035`, `0036`, `0037` objects are absent in the source `0034` schema and continue
to be introduced by those unchanged migrations. Conditional earlier migrations
retain the same compatible preexisting objects they saw under the old bootstrap.

Why not freeze only Git HEAD's model definitions? An isolated experiment reached
head but omitted lobby tables, auction buyout/instance constraints and other
established metadata. That candidate was rejected. Why not skip duplicate DDL?
The ORM copy lacked the canonical reservation server default and could admit an
incompatible column. No `IF NOT EXISTS`, exception suppression, revision stamping
shortcut or reservation-accounting change is used by the repair.

Compatibility consequences:

* This changes `0001` **only for new empty PostgreSQL schemas**. Any database
  already stamped `0001` or later skips it; `0034 → 0037` executes the original
  three scripts byte-for-byte. Source head remains `0037`.
* Unversioned/nonempty PostgreSQL schemas now fail explicitly before any bootstrap
  DDL. The old `checkfirst` behavior could silently accept incompatible objects;
  automatic adoption is not a supported recovery procedure. No existing schema
  is repaired, dropped, normalized or stamped by this code.
* The legacy non-PostgreSQL path and existing downgrade behavior are unchanged.
  This is not a claim that the entire chain supports SQLite or destructive
  downgrades; `0031` and protected M0 history already forbid some downgrades.
* The frozen file must not be regenerated from live ORM models. Future changes
  need explicit revisions. Package this SQL file alongside migrations.

Acceptance is PostgreSQL-only: empty bootstrap; staged `0034` with nonzero bid,
reservation, ownership and ledger rows; repeat upgrade; incompatible/unversioned
schemas; full structural comparison; constraint/transaction checks and database
isolation. See `tests/test_postgres_bootstrap.py` and the R1 reports.
