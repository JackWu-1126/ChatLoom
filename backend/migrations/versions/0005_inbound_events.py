"""Add inbound_events: webhook events already handled, so a redelivery is processed once

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-12
"""

from alembic import op
import sqlalchemy as sa

import app.models

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A pre-migration development database may already have the table (create_all ran before it was stamped).
    if "inbound_events" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "inbound_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("bot_id", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("event_key", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("claimed_at", app.models.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["bot_id"], ["bots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("bot_id", "channel", "event_key", name="uq_inbound_events_bot_channel_key"),
    )
    with op.batch_alter_table("inbound_events", schema=None) as batch_op:
        batch_op.create_index("ix_inbound_events_claimed_at", ["claimed_at"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("inbound_events", schema=None) as batch_op:
        batch_op.drop_index("ix_inbound_events_claimed_at")
    op.drop_table("inbound_events")
