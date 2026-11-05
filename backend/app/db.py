from collections.abc import Iterator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import DATABASE_URL

_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=_connect_args)

if DATABASE_URL.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_conn, _record):
        # SQLite ignores ON DELETE CASCADE unless this is set per connection.
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def add_missing_columns() -> None:
    """Bring a pre-migration development database (made by create_all) level with the models.

    Only used once, before such a database is stamped with the baseline revision; later schema changes are
    Alembic migrations. New columns must be nullable or have a server_default, since old rows need a value.
    """
    with engine.begin() as conn:  # inspect on the same connection: another pooled one may see a stale schema
        insp = inspect(conn)
        tables = set(insp.get_table_names())
        for table in Base.metadata.sorted_tables:
            if table.name not in tables:
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}"
                if col.server_default is not None:
                    ddl += f" DEFAULT '{col.server_default.arg}'"
                    if not col.nullable:
                        ddl += " NOT NULL"
                conn.execute(text(ddl))
            indexes = {i["name"] for i in insp.get_indexes(table.name)}
            for index in table.indexes:
                if index.name not in indexes:
                    index.create(conn)


BASELINE_REVISION = "0001"


def prepare_database() -> None:
    """Bring the schema up to date with Alembic (backend/migrations).

    Databases created before migrations existed (by create_all) are completed with add_missing_columns(),
    marked as the baseline revision, and then upgraded like any other.
    """
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from . import models  # noqa: F401  (create_all / add_missing_columns need every table registered)

    cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    tables = set(inspect(engine).get_table_names())
    if tables and "alembic_version" not in tables:
        Base.metadata.create_all(engine)
        add_missing_columns()
        command.stamp(cfg, BASELINE_REVISION)
    command.upgrade(cfg, "head")
