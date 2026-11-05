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


def test_upgrade_with_idle_caller_connection_keeps_rows_and_restores_fk(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with eng.connect() as conn:  # not in a transaction: same path as an engine-owned connection
        assert not conn.in_transaction()
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
        cfg.attributes.pop("connection")
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1  # same connection, after the migration
    assert _version(eng) == "0003"
    _assert_preserved(eng, before)
    _assert_fk_on_everywhere(eng)


@pytest.mark.parametrize("how", ["begin_with_write", "begin_idle", "autobegun_by_a_read"])
def test_refuses_connection_already_in_transaction(mig, how):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with eng.connect() as conn:
        if how == "begin_with_write":
            conn.begin()
            conn.execute(text("UPDATE bots SET name = 'X'"))
        elif how == "begin_idle":
            conn.begin()
        else:
            conn.execute(text("SELECT 1"))
        assert conn.in_transaction()
        cfg.attributes["connection"] = conn
        with pytest.raises(RuntimeError, match="already in a transaction"):
            command.upgrade(cfg, "head")
        cfg.attributes.pop("connection")
        # Nothing of the caller's was touched: transaction open, write pending, pragma unchanged.
        assert conn.in_transaction()
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        if how == "begin_with_write":
            assert conn.execute(text("SELECT name FROM bots")).scalar() == "X"
            conn.commit()  # the caller can still decide
        else:
            conn.rollback()
    assert _version(eng) == "0001"
    if how == "begin_with_write":
        with eng.connect() as c:
            assert c.execute(text("SELECT name FROM bots")).scalar() == "X"
    else:
        _assert_preserved(eng, before)
    _assert_fk_on_everywhere(eng)


def test_refused_connection_write_can_be_rolled_back_by_caller(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with pytest.raises(RuntimeError, match="already in a transaction"):
        with eng.begin() as conn:  # engine.begin() rolls back when the block raises
            conn.execute(text("UPDATE bots SET name = 'X'"))
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
    cfg.attributes.pop("connection")
    _assert_preserved(eng, before)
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


def test_failed_migration_rolls_back_its_own_writes(mig, tmp_path):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    bad = _boom_config(tmp_path, '    op.execute("UPDATE bots SET name = \'X\'")\n    raise RuntimeError("boom")\n')
    with pytest.raises(RuntimeError, match="boom"):
        command.upgrade(bad, "head")
    with eng.connect() as c:
        assert c.execute(text("SELECT name FROM bots")).scalar() == "Shop"
    _assert_fk_on_everywhere(eng)


def test_migration_creating_new_violation_fails_and_rolls_back(mig, tmp_path):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    bad = _boom_config(tmp_path, '    op.execute("DELETE FROM bots WHERE id = 1")\n')  # would orphan contacts
    with pytest.raises(RuntimeError, match="new foreign key violation"):
        command.upgrade(bad, "head")
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM bots")).scalar() == 1  # rolled back
        assert c.execute(text("SELECT count(*) FROM contacts")).scalar() == 1
        assert c.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
    assert _version(eng) == "0003"
    _assert_fk_on_everywhere(eng)


def _orphan(eng) -> None:
    """An old violation: a contact whose bot does not exist (written with foreign keys off)."""
    raw = eng.raw_connection()
    try:
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute(
            "INSERT INTO contacts (id, bot_id, channel, external_id, display_name, params, state, inbox_status, note, created_at, last_seen_at) "
            f"VALUES (99, 777, 'line', 'ORPHAN', 'O', '{{}}', '{{}}', 'open', '', '{TS}', '{TS}')"
        )
        raw.commit()
    finally:
        raw.close()  # the pooled connection is reset by the app listener only on connect, so drop it
    eng.dispose()


def test_preexisting_violations_do_not_block_migration_but_warn(mig, caplog):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    _orphan(eng)
    with eng.connect() as c:
        assert len(c.exec_driver_sql("PRAGMA foreign_key_check").fetchall()) == 1
    with caplog.at_level("WARNING", logger="alembic.env"):
        command.upgrade(cfg, "head")  # 0002 rebuilds bots/users; the old orphan must not be reported as new
    assert _version(eng) == "0003"
    assert "already has 1 foreign key violation" in caplog.text
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM contacts WHERE id = 99")).scalar() == 1  # left alone
    after = _snapshot(eng)
    for t in ("bots", "users", "user_bots", "auth_sessions", "broadcasts"):
        assert len(after[t]) == len(before[t])
    _assert_fk_on_everywhere(eng)


def test_changed_old_violation_counts_as_new(mig, tmp_path):
    """Same table, same parent, same count, but a different dangling value: not the old violation."""
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    _orphan(eng)  # contact 99 -> bot 777
    bad = _boom_config(tmp_path, '    op.execute("UPDATE contacts SET bot_id = 888 WHERE id = 99")\n')
    with pytest.raises(RuntimeError, match="new foreign key violation"):
        command.upgrade(bad, "head")


def test_old_violation_in_a_rebuilt_table_is_not_new(mig, tmp_path):
    """Rebuilding the table that holds the old violation (its rowid may change) must not count as a new one."""
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    _orphan(eng)
    with eng.begin() as c:
        c.execute(text("DELETE FROM contacts WHERE id = 1"))  # the orphan's position in the table shifts
    ok = _boom_config(
        tmp_path,
        "    import sqlalchemy as sa\n"
        '    with op.batch_alter_table("contacts") as b:\n'
        '        b.alter_column("note", existing_type=sa.Text(), nullable=True)\n',
    )
    command.upgrade(ok, "head")
    assert _version(eng) == "0004"
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM contacts WHERE id = 99")).scalar() == 1
    _assert_fk_on_everywhere(eng)


def test_new_violation_is_still_caught_when_old_ones_exist(mig, tmp_path):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    _orphan(eng)
    bad = _boom_config(tmp_path, '    op.execute("DELETE FROM bots WHERE id = 1")\n')
    with pytest.raises(RuntimeError, match="new foreign key violation"):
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
