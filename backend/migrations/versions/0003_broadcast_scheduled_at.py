"""Add broadcasts.scheduled_at for scheduled broadcasts

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-05
"""

from alembic import op
import sqlalchemy as sa

import app.models

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A pre-migration database was already completed from the current models by add_missing_columns()
    # (which adds this column and index) before being stamped 0001, so create each only if missing.
    insp = sa.inspect(op.get_bind())
    if "scheduled_at" not in {c["name"] for c in insp.get_columns("broadcasts")}:
        op.add_column("broadcasts", sa.Column("scheduled_at", app.models.UTCDateTime(), nullable=True))
    if "ix_broadcasts_scheduled_at" not in {i["name"] for i in insp.get_indexes("broadcasts")}:
        op.create_index(op.f("ix_broadcasts_scheduled_at"), "broadcasts", ["scheduled_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_broadcasts_scheduled_at"), table_name="broadcasts")
    op.drop_column("broadcasts", "scheduled_at")
