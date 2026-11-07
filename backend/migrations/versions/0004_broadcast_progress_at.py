"""Add broadcasts.progress_at; the status "interrupted" needs no schema change (status is a plain string)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-07
"""

from alembic import op
import sqlalchemy as sa

import app.models

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_broadcasts = sa.table(
    "broadcasts",
    sa.column("status", sa.String),
    sa.column("progress_at", app.models.UTCDateTime()),
)


def upgrade() -> None:
    # A pre-migration database was already completed from the current models by add_missing_columns() before being
    # stamped 0001, so add the column only if it is missing.
    insp = sa.inspect(op.get_bind())
    if "progress_at" not in {c["name"] for c in insp.get_columns("broadcasts")}:
        with op.batch_alter_table("broadcasts", schema=None) as batch_op:
            batch_op.add_column(sa.Column("progress_at", app.models.UTCDateTime(), nullable=True))
    # Rows left in "sending" by older code have no progress time. Give them the time of this upgrade: the scheduler
    # then marks them "interrupted" once the normal threshold has passed (older code never wrote progress, so a send
    # that is still running on an old process is not declared dead at once). They are never retried.
    op.execute(
        _broadcasts.update()
        .where(_broadcasts.c.status == "sending", _broadcasts.c.progress_at.is_(None))
        .values(progress_at=app.models.utcnow())
    )


def downgrade() -> None:
    # Older code does not know "interrupted" and would show it as an unknown status. "partial" (needs attention, do not
    # resend blindly) is the closest old status; the explanation stays in the error text.
    op.execute(_broadcasts.update().where(_broadcasts.c.status == "interrupted").values(status="partial"))
    with op.batch_alter_table("broadcasts", schema=None) as batch_op:
        batch_op.drop_column("progress_at")
