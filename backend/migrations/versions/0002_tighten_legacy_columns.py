"""Tighten columns that early development databases gained as nullable

Before migrations existed, add_missing_columns() added these without NOT NULL. Fresh databases already have
NOT NULL, so for them this only re-applies the same constraint.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-02
"""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

COLUMNS = [
    ("bots", "line_basic_id", sa.String(length=50), "''"),
    ("bots", "meta_page_token", sa.Text(), "''"),
    ("bots", "meta_app_secret", sa.String(length=200), "''"),
    ("users", "available", sa.Boolean(), "1"),
]


def upgrade() -> None:
    for table, column, _, default in COLUMNS:
        value = "TRUE" if default == "1" and op.get_bind().dialect.name == "postgresql" else default
        op.execute(f"UPDATE {table} SET {column} = {value} WHERE {column} IS NULL")
    for table in ("bots", "users"):
        with op.batch_alter_table(table) as batch:
            for t, column, type_, _ in COLUMNS:
                if t == table:
                    batch.alter_column(column, existing_type=type_, nullable=False)


def downgrade() -> None:
    for table in ("bots", "users"):
        with op.batch_alter_table(table) as batch:
            for t, column, type_, _ in COLUMNS:
                if t == table:
                    batch.alter_column(column, existing_type=type_, nullable=True)
