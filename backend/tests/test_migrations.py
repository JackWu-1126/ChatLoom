"""SQLite batch migrations must not cascade-delete child rows, and must give foreign keys back afterwards.

All databases here are throwaway files in tmp_path. Rows are written with raw SQL because the current models
are newer than revision 0001.
"""

import shutil
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, text

import app.db

BACKEND = Path(__file__).resolve().parent.parent
TS = "2026-01-01 00:00:00.000000"

SEED = [
    ("bots", "INSERT INTO bots (id, name, line_channel_secret, line_access_token, created_at) VALUES (1, 'Shop', 's', 't', :ts)"),
    ("users", "INSERT INTO users (id, email, name, password_hash, role, active, created_at) VALUES (1, 'a@x.io', 'Ann', 'h', 'admin', 1, :ts)"),
    ("user_bots", "INSERT INTO user_bots (user_id, bot_id) VALUES (1, 1)"),
    ("auth_sessions", "INSERT INTO auth_sessions (id, user_id, token_hash, created_at, expires_at) VALUES (1, 1, 'tok', :ts, :ts)"),
    (
        "contacts",
        "INSERT INTO contacts (id, bot_id, channel, external_id, display_name, params, state, inbox_status, note, created_at, last_seen_at) "
        "VALUES (1, 1, 'line', 'U1', 'Bob', '{\"k\": 1}', '{}', 'open', 'n', :ts, :ts)",
    ),
    (
        "broadcasts",
        "INSERT INTO broadcasts (id, bot_id, name, conditions, message, status, sent_count, error, created_at) "
        "VALUES (1, 1, 'B', '[]', '{\"type\": \"text\"}', 'draft', 0, '', :ts)",
    ),
]
TABLES = [t for t, _ in SEED]

BOOM_HEADER = 'revision = "0004"\ndown_revision = "0003"\nbranch_labels = None\ndepends_on = None\n'


def _make_engine(path: Path):
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # same as app/db.py
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return eng


@pytest.fixture
def mig(tmp_path, monkeypatch):
    """A throwaway engine that env.py (and db.prepare_database) will use, plus an Alembic config."""
    eng = _make_engine(tmp_path / "m.db")
    monkeypatch.setattr(app.db, "engine", eng)
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    yield eng, cfg
    eng.dispose()


def _boom_config(tmp_path, upgrade_body: str) -> Config:
    """A copy of the migrations (same env.py) plus a revision 0004 whose upgrade fails."""
    scripts = tmp_path / "migrations"
    shutil.copytree(BACKEND / "migrations", scripts, ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "versions" / "0004_boom.py").write_text(
        "from alembic import op\n" + BOOM_HEADER + "def upgrade():\n" + upgrade_body + "def downgrade():\n    pass\n"
    )
    bad = Config(str(BACKEND / "alembic.ini"))
    bad.set_main_option("script_location", str(scripts))
    bad.attributes["configure_logger"] = False
    return bad


def _seed(eng) -> None:
    with eng.begin() as c:
        for _, sql in SEED:
            c.execute(text(sql), {"ts": TS})


def _snapshot(eng) -> dict:
    with eng.connect() as c:
        return {t: [dict(r) for r in c.execute(text(f"SELECT * FROM {t} ORDER BY 1")).mappings()] for t in TABLES}


def _assert_preserved(eng, before: dict) -> None:
    after = _snapshot(eng)
    for t in TABLES:
        assert len(after[t]) == len(before[t]) == 1, f"{t} lost rows"
        # Columns added by later revisions (e.g. broadcasts.scheduled_at) are not in `before`.
        assert {k: after[t][0][k] for k in before[t][0]} == before[t][0], f"{t} row changed"
    with eng.connect() as c:
        assert c.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


def _assert_fk_on_everywhere(eng) -> None:
    # Check out several connections at once; the pool hands back the one the migration used.
    conns = [eng.connect() for _ in range(3)]
    try:
        assert [c.exec_driver_sql("PRAGMA foreign_keys").scalar() for c in conns] == [1, 1, 1]
    finally:
        for c in conns:
            c.close()


def _version(eng) -> str:
    with eng.connect() as c:
        return c.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _at_0001_with_data(eng, cfg) -> dict:
    command.upgrade(cfg, "0001")
    _seed(eng)
    return _snapshot(eng)


def test_upgrade_from_0001_keeps_child_rows(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    command.upgrade(cfg, "head")
    _assert_preserved(eng, before)
    assert _version(eng) == "0003"
    _assert_fk_on_everywhere(eng)


def test_prepare_database_on_unversioned_legacy_db_keeps_child_rows(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with eng.begin() as c:
        c.execute(text("DROP TABLE alembic_version"))  # a database made by create_all, before migrations existed
    app.db.prepare_database()
    _assert_preserved(eng, before)
    assert _version(eng) == "0003"
    _assert_fk_on_everywhere(eng)


def test_upgrade_with_caller_supplied_connection_keeps_rows_and_restores_fk(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with eng.begin() as conn:  # the caller owns the transaction
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    cfg.attributes.pop("connection")
    _assert_preserved(eng, before)
    assert _version(eng) == "0003"
    _assert_fk_on_everywhere(eng)


def test_caller_supplied_connection_is_not_committed_by_env(mig):
    """The caller's transaction is theirs: rolling it back must undo the migration."""
    eng, cfg = mig
    _at_0001_with_data(eng, cfg)
    conn = eng.connect()
    trans = conn.begin()
    cfg.attributes["connection"] = conn
    command.upgrade(cfg, "head")
    cfg.attributes.pop("connection")
    trans.rollback()
    conn.close()
    assert _version(eng) == "0001"
    _assert_fk_on_everywhere(eng)


def test_failed_migration_still_restores_foreign_keys(mig, tmp_path):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    command.upgrade(cfg, "head")
    bad = _boom_config(
        tmp_path, '    fk = op.get_bind().exec_driver_sql("PRAGMA foreign_keys").scalar()\n    raise RuntimeError(f"boom fk={fk}")\n'
    )
    with pytest.raises(RuntimeError, match="boom fk=0"):  # the migration ran with foreign keys off
        command.upgrade(bad, "head")
    _assert_fk_on_everywhere(eng)
    _assert_preserved(eng, before)


def test_failed_migration_with_caller_connection_restores_foreign_keys(mig, tmp_path):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    # A pending write means the pragma can no longer be changed inside the caller's transaction.
    bad = _boom_config(tmp_path, '    op.execute("UPDATE bots SET name = name")\n    raise RuntimeError("boom")\n')
    with pytest.raises(RuntimeError, match="boom"):
        with eng.begin() as conn:
            bad.attributes["connection"] = conn
            command.upgrade(bad, "head")
    _assert_fk_on_everywhere(eng)


def test_downgrade_keeps_child_rows(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0002")  # 0003: drop index and column
    _assert_preserved(eng, before)
    command.downgrade(cfg, "0001")  # 0002: rebuilds bots and users
    _assert_preserved(eng, before)
    assert _version(eng) == "0001"
    _assert_fk_on_everywhere(eng)


def test_cascade_still_works_after_migration(mig):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    with eng.begin() as c:
        c.execute(text("DELETE FROM bots WHERE id = 1"))
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM contacts")).scalar() == 0


def test_refuses_to_run_when_foreign_keys_cannot_be_disabled(mig):
    """With a write already pending in the caller's transaction SQLite ignores the pragma; do not migrate blind."""
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with pytest.raises(RuntimeError, match="Cannot disable SQLite foreign keys"):
        with eng.begin() as conn:
            conn.execute(text("UPDATE bots SET name = name"))
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
    cfg.attributes.pop("connection")
    assert _version(eng) == "0001"
    _assert_preserved(eng, before)
    _assert_fk_on_everywhere(eng)
