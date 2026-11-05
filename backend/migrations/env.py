import logging
from collections import Counter
from logging.config import fileConfig

from alembic import context

from app import models  # noqa: F401  (registers every table on Base.metadata)
from app.db import Base, engine

config = context.config
# The app runs migrations at startup and keeps its own logging; only the CLI configures logging from alembic.ini.
if config.config_file_name and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

log = logging.getLogger("alembic.env")


def run() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        if connection.dialect.name == "sqlite" and connection.in_transaction():
            # SQLite ignores PRAGMA foreign_keys inside a transaction, so the guard below could not work, and we
            # must not end or alter a transaction that belongs to the caller.
            raise RuntimeError(
                "Cannot run migrations on a SQLite connection that is already in a transaction "
                "(e.g. from engine.begin()): foreign keys cannot be disabled inside it, and batch migrations "
                "would silently delete child rows. End the transaction first (commit or roll back), "
                "then pass the idle connection."
            )
        _run_guarded(connection)
        return
    with engine.connect() as conn:
        _run_guarded(conn)


def _set_foreign_keys(connection, on: bool) -> bool:
    """Set PRAGMA foreign_keys and report whether it took effect (SQLite silently ignores it inside a transaction)."""
    connection.exec_driver_sql(f"PRAGMA foreign_keys={'ON' if on else 'OFF'}")
    return connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == (1 if on else 0)


def _violations(connection) -> Counter:
    """Foreign key violations as a multiset keyed by (table, parent table, the row's FK column values).

    PRAGMA foreign_key_check reports rowid and fkid, which can change when a table is rebuilt, so they are not
    used as the key; the values of the offending foreign key columns are.
    """
    found: Counter = Counter()
    fk_columns: dict = {}
    for table, rowid, parent, fkid in connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall():
        if table not in fk_columns:
            rows = connection.exec_driver_sql(f'PRAGMA foreign_key_list("{table}")').fetchall()
            by_id: dict = {}
            for row in rows:  # (id, seq, table, from, to, ...)
                by_id.setdefault(row[0], []).append(row[3])
            fk_columns[table] = by_id
        values = ()
        cols = fk_columns[table].get(fkid)
        if cols and rowid is not None:
            select = ", ".join(f'"{c}"' for c in cols)
            values = tuple(connection.exec_driver_sql(f'SELECT {select} FROM "{table}" WHERE rowid = ?', (rowid,)).fetchone() or ())
        found[(table, parent, values)] += 1
    return found


def _run_guarded(connection) -> None:
    """Run migrations with SQLite foreign keys off, then fail if the migration created new violations.

    SQLite's batch_alter_table drops and recreates the table; with foreign keys on, the DROP fires ON DELETE
    CASCADE and silently empties every child table. The application turns the pragma on for every connection
    (app/db.py), so it must be off here and restored afterwards. Other databases are untouched.
    """
    if connection.dialect.name != "sqlite":
        _run(connection)
        return
    was_on = connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    if was_on and not _set_foreign_keys(connection, False):
        raise RuntimeError("Cannot disable SQLite foreign keys for the migration; refusing to run.")
    # Everything after this point must be inside the try: whatever fails, the pragma has to be given back.
    try:
        before = _violations(connection)  # raises on e.g. "foreign key mismatch" or a locked database: not swallowed
        if before:
            log.warning("Database already has %d foreign key violation(s) before migrating; ignoring them.", sum(before.values()))
        connection.commit()  # end the implicit transaction so Alembic manages (and commits) its own
        dbapi = connection.connection.dbapi_connection
        old_isolation = dbapi.isolation_level
        # SQLite upgrades are ONE transaction: on failure everything, schema included, returns to the state before
        # the upgrade, and the version stamp matches the schema. pysqlite does not open a transaction before DDL
        # (only before DML), so it is switched to manual mode (isolation_level None) and _run issues BEGIN itself.
        dbapi.isolation_level = None
        try:
            _run(connection, before)
        finally:
            try:
                dbapi.isolation_level = old_isolation
                if dbapi.isolation_level != old_isolation:
                    raise RuntimeError("isolation_level not restored")
            except Exception:
                connection.invalidate()  # never hand a connection in manual-commit mode back to the pool
    finally:
        if was_on:
            try:
                ok = _set_foreign_keys(connection, True)
                connection.commit()
                if not ok:
                    connection.invalidate()  # never hand a connection without cascades back to the pool
            except Exception:
                connection.invalidate()


def _run(connection, violations_before: Counter | None = None) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=connection.dialect.name == "sqlite",  # SQLite can't ALTER most things in place
        compare_type=True,
        user_module_prefix="app.models.",
        transactional_ddl=True if connection.dialect.name == "sqlite" else None,
        transaction_per_migration=False,
    )
    with context.begin_transaction():
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN")  # the DBAPI is in manual mode (see _run_guarded): DDL is in the transaction
        context.run_migrations()
        if violations_before is not None:  # inside the transaction block, so a failure rolls everything back
            new = _violations(connection) - violations_before
            if new:
                raise RuntimeError(
                    f"Migration left {sum(new.values())} new foreign key violation(s) (table, parent, values): {dict(new)}"
                )


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) migrations are not supported; run against a database.")
run()
