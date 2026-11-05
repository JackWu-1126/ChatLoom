from logging.config import fileConfig

from alembic import context
from sqlalchemy import event

from app import models  # noqa: F401  (registers every table on Base.metadata)
from app.db import Base, engine

config = context.config
# The app runs migrations at startup and keeps its own logging; only the CLI configures logging from alembic.ini.
if config.config_file_name and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)


def run() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run_guarded(connection, owns_transaction=False)
        return
    with engine.connect() as conn:
        _run_guarded(conn, owns_transaction=True)


def _set_foreign_keys(connection, on: bool) -> bool:
    """Set PRAGMA foreign_keys and report whether it took effect (SQLite silently ignores it inside a transaction)."""
    connection.exec_driver_sql(f"PRAGMA foreign_keys={'ON' if on else 'OFF'}")
    return connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == (1 if on else 0)


def _run_guarded(connection, owns_transaction: bool) -> None:
    """Run migrations with SQLite foreign keys off.

    SQLite's batch_alter_table drops and recreates the table; with foreign keys on, the DROP fires ON DELETE
    CASCADE and silently empties every child table. The application turns the pragma on for every connection
    (app/db.py), so it must be off here and restored afterwards. Other databases are untouched.
    """
    if connection.dialect.name != "sqlite":
        _run(connection)
        return
    was_on = connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    if was_on and not _set_foreign_keys(connection, False):
        raise RuntimeError(
            "Cannot disable SQLite foreign keys for the migration (is a transaction already open with writes?); "
            "refusing to run, since batch migrations would silently delete child rows."
        )
    if owns_transaction:
        connection.commit()  # end the implicit transaction so Alembic manages (and commits) its own
    try:
        _run(connection)
    finally:
        if was_on:
            _restore_foreign_keys(connection, owns_transaction)


def _restore_foreign_keys(connection, owns_transaction: bool) -> None:
    try:
        if owns_transaction:
            ok = _set_foreign_keys(connection, True)
            connection.commit()
            if not ok:
                connection.invalidate()  # never hand a connection without cascades back to the pool
            return
        # The caller owns the transaction: a pending write makes the pragma a no-op, and we must not end it.
        if _set_foreign_keys(connection, True):
            return
    except Exception:
        pass
    # Re-enable it as soon as the caller's transaction ends and the connection goes back to the pool.
    pool = connection.engine.pool
    dbapi_conn = connection.connection.dbapi_connection

    def reenable(conn, record, reset_state):
        if conn is dbapi_conn:
            conn.execute("PRAGMA foreign_keys=ON")
            event.remove(pool, "reset", reenable)

    event.listen(pool, "reset", reenable)


def _run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=connection.dialect.name == "sqlite",  # SQLite can't ALTER most things in place
        compare_type=True,
        user_module_prefix="app.models.",
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) migrations are not supported; run against a database.")
run()
