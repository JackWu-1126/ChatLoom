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
import app.models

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

BOOM_HEADER = 'revision = "0006"\ndown_revision = "0005"\nbranch_labels = None\ndepends_on = None\n'


def _make_engine(path: Path):
    eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 0.3})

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
    """A copy of the migrations (same env.py) plus a revision 0006 whose upgrade fails."""
    scripts = tmp_path / "migrations"
    shutil.copytree(BACKEND / "migrations", scripts, ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "versions" / "0006_boom.py").write_text(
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
        # and none was handed back in the manual-commit mode the migration used
        assert [c.connection.dbapi_connection.isolation_level for c in conns] == ["", "", ""]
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
    assert _version(eng) == "0005"
    _assert_fk_on_everywhere(eng)


def test_prepare_database_on_unversioned_legacy_db_keeps_child_rows(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with eng.begin() as c:
        c.execute(text("DROP TABLE alembic_version"))  # a database made by create_all, before migrations existed
    app.db.prepare_database()
    _assert_preserved(eng, before)
    assert _version(eng) == "0005"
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
    assert _version(eng) == "0005"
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
    assert _version(eng) == "0005"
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
    assert _version(eng) == "0005"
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
    assert _version(eng) == "0006"
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM contacts WHERE id = 99")).scalar() == 1
    _assert_fk_on_everywhere(eng)


def _assert_cascade_on_pooled_connections(eng) -> None:
    """foreign_keys is 1 on every pooled connection and ON DELETE CASCADE really fires."""
    _assert_fk_on_everywhere(eng)
    with eng.begin() as c:
        c.execute(text("DELETE FROM bots WHERE id = 1"))
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM contacts WHERE id = 1")).scalar() == 0


def test_lock_during_pre_check_still_restores_foreign_keys(mig):
    import sqlite3

    eng, cfg = mig
    command.upgrade(cfg, "0001")
    _seed(eng)
    path = eng.url.database
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(Exception, match="locked"):
            command.upgrade(cfg, "head")
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert _version(eng) == "0001"
    _assert_cascade_on_pooled_connections(eng)


def test_foreign_key_mismatch_fails_clearly_and_still_restores_foreign_keys(mig):
    eng, cfg = mig
    command.upgrade(cfg, "0001")
    _seed(eng)
    with eng.begin() as c:  # a child referencing a non-unique column: foreign_key_check itself errors
        c.execute(text("CREATE TABLE zz_parent (a INTEGER)"))
        c.execute(text("CREATE TABLE zz_child (b INTEGER REFERENCES zz_parent(a))"))
    with pytest.raises(Exception, match="foreign key mismatch"):
        command.upgrade(cfg, "head")
    assert _version(eng) == "0001"
    _assert_cascade_on_pooled_connections(eng)


def test_refuses_when_a_raw_dbapi_transaction_is_open(mig):
    """A transaction SQLAlchemy does not know about also makes the pragma a no-op: refuse, touch nothing."""
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    with eng.connect() as conn:
        raw = conn.connection.dbapi_connection
        raw.execute("BEGIN")
        assert not conn.in_transaction() and raw.in_transaction
        cfg.attributes["connection"] = conn
        with pytest.raises(RuntimeError, match="Cannot disable SQLite foreign keys"):
            command.upgrade(cfg, "head")
        cfg.attributes.pop("connection")
        assert raw.in_transaction  # not committed, not rolled back
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        raw.execute("ROLLBACK")
    assert _version(eng) == "0001"
    _assert_preserved(eng, before)


def test_extra_orphan_to_the_same_missing_parent_is_new(mig, tmp_path):
    """Violations are compared as a multiset: a second orphan of an already-dangling parent is still new."""
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    _orphan(eng)  # contact 99 -> bot 777
    body = (
        '    op.execute("INSERT INTO contacts (id, bot_id, channel, external_id, display_name, params, state, '
        "inbox_status, note, created_at, last_seen_at) VALUES (100, 777, 'line', 'ORPHAN2', 'O', '{}', '{}', "
        f"'open', '', '{TS}', '{TS}')\")\n"
    )
    bad = _boom_config(tmp_path, body)
    with pytest.raises(RuntimeError, match="new foreign key violation"):
        command.upgrade(bad, "head")
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM contacts WHERE id = 100")).scalar() == 0


# ---- the whole upgrade or downgrade is one transaction, schema included -------------------------------------

def _state(eng) -> dict:
    with eng.connect() as c:
        schema = sorted(tuple(r) for r in c.exec_driver_sql("SELECT type, name, sql FROM sqlite_master"))
        names = {r[1] for r in schema}
        version = (
            [r[0] for r in c.exec_driver_sql("SELECT version_num FROM alembic_version")] if "alembic_version" in names else None
        )
    data = _snapshot(eng) if "contacts" in names else None
    return {"schema": schema, "version": version, "data": data}


def _revision_cfg(tmp_path, revisions: dict) -> tuple:
    """Copy the migrations and add revisions {"0006": (down, upgrade_body), ...}. Returns (config, rewrite)."""
    scripts = tmp_path / "migrations"
    if not scripts.exists():
        shutil.copytree(BACKEND / "migrations", scripts, ignore=shutil.ignore_patterns("__pycache__"))
    for rev, (down, body) in revisions.items():
        (scripts / "versions" / f"{rev}_x.py").write_text(
            "import sqlalchemy as sa\nfrom alembic import op\n"
            f'revision = "{rev}"\ndown_revision = "{down}"\nbranch_labels = None\ndepends_on = None\n'
            f"def upgrade():\n{body}def downgrade():\n    pass\n"
        )
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(scripts))
    c.attributes["configure_logger"] = False
    return c


ADD_COLUMN = '    op.add_column("bots", sa.Column("zzz", sa.Integer()))\n'
BATCH = '    with op.batch_alter_table("contacts") as b:\n        b.alter_column("note", existing_type=sa.Text(), nullable=True)\n'
BOOM = '    raise RuntimeError("boom")\n'
NOOP = "    pass\n"


@pytest.mark.parametrize(
    "first, second",
    [
        (ADD_COLUMN + BOOM, None),  # the failing migration starts with DDL
        (BATCH + BOOM, None),  # ... or with a batch rebuild
        (ADD_COLUMN, BOOM),  # an earlier DDL migration, then a later one fails
        (BATCH, BOOM),  # an earlier batch migration, then a later one fails
    ],
    ids=["ddl_then_fail", "batch_then_fail", "ddl_migration_then_next_fails", "batch_migration_then_next_fails"],
)
def test_failed_upgrade_restores_schema_version_and_data_and_can_be_rerun(mig, tmp_path, first, second):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    before = _state(eng)
    revs = {"0006": ("0005", first)}
    if second is not None:
        revs["0007"] = ("0006", second)
    with pytest.raises(RuntimeError, match="boom"):
        command.upgrade(_revision_cfg(tmp_path, revs), "head")
    assert _state(eng) == before  # version, every table/index definition, every row
    assert not [r for r in before["schema"] if "_alembic_tmp" in r[1]]
    revs["0007" if second is not None else "0006"] = ("0006" if second is not None else "0005", NOOP)
    command.upgrade(_revision_cfg(tmp_path, revs), "head")  # the fixed migration runs from a clean state
    assert _version(eng) == ("0007" if second is not None else "0006")
    _assert_fk_on_everywhere(eng)


def test_migrations_run_in_manual_transaction_mode_inside_a_transaction(mig, tmp_path):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    probe = (
        "    raw = op.get_bind().connection.dbapi_connection\n"
        '    raise RuntimeError(f"iso={raw.isolation_level} in_tx={raw.in_transaction}")\n'
    )
    with pytest.raises(RuntimeError, match="iso=None in_tx=True"):
        command.upgrade(_revision_cfg(tmp_path, {"0006": ("0005", probe)}), "head")
    _assert_fk_on_everywhere(eng)  # also checks isolation_level is back to the default


def test_failed_upgrade_of_empty_database_leaves_it_empty_and_can_be_rerun(mig, tmp_path):
    eng, cfg = mig
    before = _state(eng)
    assert before["schema"] == []
    bad = _revision_cfg(tmp_path, {"0006": ("0005", BOOM)})
    with pytest.raises(RuntimeError, match="boom"):
        command.upgrade(bad, "head")
    assert _state(eng) == before  # not even alembic_version or the 29 tables
    command.upgrade(_revision_cfg(tmp_path, {"0006": ("0005", NOOP)}), "head")
    assert _version(eng) == "0006"


def test_failed_downgrade_restores_schema_version_and_data_and_can_be_rerun(mig, tmp_path):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    before = _state(eng)
    c = _revision_cfg(tmp_path, {})
    f = tmp_path / "migrations" / "versions" / "0002_tighten_legacy_columns.py"
    original = f.read_text(encoding="utf-8")
    f.write_text(original + '    raise RuntimeError("boom")\n', encoding="utf-8")  # after 0002's batch downgrade
    with pytest.raises(RuntimeError, match="boom"):  # 0004's and 0003's downgrades already ran first
        command.downgrade(c, "0001")
    assert _state(eng) == before
    f.write_text(original, encoding="utf-8")
    command.downgrade(c, "0001")
    assert _version(eng) == "0001"
    _assert_fk_on_everywhere(eng)


def test_new_violation_after_leading_ddl_rolls_back_schema_too(mig, tmp_path):
    eng, cfg = mig
    command.upgrade(cfg, "head")
    _seed(eng)
    before = _state(eng)
    bad = _revision_cfg(tmp_path, {"0006": ("0005", '    op.drop_table("bots")\n')})  # orphans every child table
    with pytest.raises(RuntimeError, match="new foreign key violation"):
        command.upgrade(bad, "head")
    assert _state(eng) == before  # bots still exists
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
    command.downgrade(cfg, "0002")  # 0004 and 0003: drop columns and index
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


# ---- 0004: broadcasts.progress_at and the "interrupted" status -------------------------------------------------------

_BC = (
    "INSERT INTO broadcasts (id, bot_id, name, conditions, message, status, sent_count, error, created_at, sent_at, scheduled_at) "
    "VALUES (:id, 1, :name, '[]', '{\"type\": \"text\"}', :status, :n, :err, :ts, NULL, NULL)"
)
_OLD_ROWS = [  # the broadcasts an older server could have left behind (the seed's own row is a draft named B)
    {"id": 2, "name": "stuck", "status": "sending", "n": 0, "err": ""},
    {"id": 3, "name": "done", "status": "sent", "n": 7, "err": ""},
    {"id": 4, "name": "later", "status": "scheduled", "n": 0, "err": ""},
    {"id": 5, "name": "half", "status": "partial", "n": 3, "err": "some failed"},
]


def _broadcast_rows(eng) -> list:
    with eng.connect() as c:
        return [dict(r) for r in c.execute(text("SELECT * FROM broadcasts ORDER BY id")).mappings()]


def _at_0003_with_broadcasts(eng, cfg) -> list:
    command.upgrade(cfg, "0003")
    _seed(eng)
    with eng.begin() as c:
        for row in _OLD_ROWS:
            c.execute(text(_BC), {**row, "ts": TS})
    return _broadcast_rows(eng)


def test_0004_upgrade_keeps_rows_and_gives_a_stuck_sending_row_a_progress_time(mig):
    from datetime import timedelta

    from sqlalchemy.orm import Session

    from app import broadcasts
    from app.models import Broadcast, utcnow

    eng, cfg = mig
    before = _at_0003_with_broadcasts(eng, cfg)
    command.upgrade(cfg, "head")
    assert _version(eng) == "0005"
    after = _broadcast_rows(eng)
    assert len(after) == len(before) == 5
    for old, new in zip(before, after):  # every old column unchanged
        assert {k: new[k] for k in old} == old
    progress = {r["name"]: r["progress_at"] for r in after}
    assert progress["stuck"] is not None, "a sending row from older code needs a progress time or nothing could ever mark it"
    assert [progress[n] for n in ("B", "done", "later", "half")] == [None] * 4  # only sending rows are touched
    _assert_fk_on_everywhere(eng)

    with Session(eng) as db:  # and through the app's own code: not interrupted at once, but after the normal threshold
        stuck = db.query(Broadcast).filter_by(name="stuck").one()
        assert abs((utcnow() - stuck.progress_at).total_seconds()) < 120  # the time of the upgrade
        assert broadcasts.mark_interrupted(db) == 0
        assert broadcasts.mark_interrupted(db, now=utcnow() + broadcasts.INTERRUPT_AFTER + timedelta(minutes=1)) == 1
        assert db.query(Broadcast).filter_by(name="stuck").one().status == "interrupted"
        assert db.query(Broadcast).filter_by(name="half").one().status == "partial"


def test_0004_upgrade_when_the_column_already_exists(mig):
    """A pre-migration development database was completed from the models (add_missing_columns) before being stamped."""
    eng, cfg = mig
    before = _at_0003_with_broadcasts(eng, cfg)
    with eng.begin() as c:
        c.execute(text("ALTER TABLE broadcasts ADD COLUMN progress_at DATETIME"))
    command.upgrade(cfg, "head")
    assert _version(eng) == "0005"
    after = _broadcast_rows(eng)
    assert len(after) == len(before)
    assert {r["name"]: r["progress_at"] is not None for r in after} == {"B": False, "stuck": True, "done": False, "later": False, "half": False}


def test_0004_downgrade_turns_interrupted_into_partial_and_drops_the_column(mig):
    eng, cfg = mig
    before = _at_0003_with_broadcasts(eng, cfg)
    command.upgrade(cfg, "head")
    with eng.begin() as c:
        c.execute(text("UPDATE broadcasts SET status='interrupted', error='cut off', sent_count=4 WHERE name='stuck'"))
    command.downgrade(cfg, "0003")
    assert _version(eng) == "0003"
    rows = _broadcast_rows(eng)
    assert "progress_at" not in rows[0] and len(rows) == len(before)
    by_name = {r["name"]: r for r in rows}
    assert (by_name["stuck"]["status"], by_name["stuck"]["error"], by_name["stuck"]["sent_count"]) == ("partial", "cut off", 4)
    for name in ("B", "done", "later", "half"):  # everything else exactly as it was
        assert by_name[name] == next(r for r in before if r["name"] == name)
    _assert_fk_on_everywhere(eng)
    command.upgrade(cfg, "head")  # and up again
    assert _version(eng) == "0005" and len(_broadcast_rows(eng)) == len(before)
    _assert_fk_on_everywhere(eng)


# ---- 0005: inbound_events (webhook de-duplication) ---------------------------------------------------------------------

_INBOUND = "INSERT INTO inbound_events (bot_id, channel, event_key, status, claimed_at) VALUES (1, 'line', 'k', 'done', :ts)"


def _tables(eng) -> set:
    with eng.connect() as c:
        return {r[0] for r in c.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}


def test_0005_upgrade_and_downgrade_on_sqlite(mig):
    eng, cfg = mig
    before = _at_0001_with_data(eng, cfg)
    command.upgrade(cfg, "0004")
    assert "inbound_events" not in _tables(eng)
    command.upgrade(cfg, "head")
    assert _version(eng) == "0005" and "inbound_events" in _tables(eng)
    with eng.begin() as c:
        c.execute(text(_INBOUND), {"ts": TS})
    with eng.connect() as c:  # the index exists
        assert "ix_inbound_events_claimed_at" in {r[1] for r in c.exec_driver_sql("PRAGMA index_list(inbound_events)")}
    with pytest.raises(Exception, match="UNIQUE"):  # and so does the unique key
        with eng.begin() as c:
            c.execute(text(_INBOUND), {"ts": TS})
    _assert_fk_on_everywhere(eng)

    command.downgrade(cfg, "0004")
    assert _version(eng) == "0004" and "inbound_events" not in _tables(eng)
    _assert_preserved(eng, before)
    command.upgrade(cfg, "head")  # and up again
    assert _version(eng) == "0005" and "inbound_events" in _tables(eng)
    _assert_fk_on_everywhere(eng)


def test_0005_upgrade_when_the_table_already_exists(mig):
    """A pre-migration development database was completed with create_all before being stamped."""
    eng, cfg = mig
    command.upgrade(cfg, "0004")
    app.models.InboundEvent.__table__.create(eng)
    command.upgrade(cfg, "head")
    assert _version(eng) == "0005" and "inbound_events" in _tables(eng)
