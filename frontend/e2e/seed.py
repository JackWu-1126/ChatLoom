"""Fill a throwaway database for the browser smoke tests. Run by e2e/run.sh with CHATLOOM_DATABASE_URL set.

The guard below runs BEFORE `import app`, because importing app opens the database named by that variable
(and falls back to backend/chatloom.db, the developer's real data, when it is missing).
"""
import os
import sys

url = os.environ.get("CHATLOOM_DATABASE_URL", "")
if not url.startswith("sqlite:///") or url.endswith("chatloom.db") or "smoke" not in url:
    sys.exit(f"seed.py refuses to run: CHATLOOM_DATABASE_URL must be a throwaway smoke database, got {url!r}")

from datetime import datetime, timezone  # noqa: E402

from app import auth  # noqa: E402
from app.db import SessionLocal, prepare_database  # noqa: E402
from app.models import Bot, Broadcast, User  # noqa: E402

BOT_NAME = "冒煙測試機器人"


def at(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


# (name, status, sent_at, scheduled_at, error); e2e/smoke.spec.ts expects exactly these.
BROADCASTS = [
    ("B-sent-now", "sent", "2026-03-04T05:06:07", None, ""),
    ("B-sent-scheduled", "sent", "2026-03-02T09:10:11", "2026-03-01T01:02:03", ""),
    ("B-failed", "failed", "2026-03-05T06:07:08", None, "boom"),
    ("B-partial", "partial", "2026-03-06T07:08:09", None, "Messenger/Instagram 1 人未送達：outside window"),
    # Rows written before the partial status existed: sent, but with a warning in error. The text must still show.
    ("B-sent-with-error", "sent", "2026-03-07T08:09:10", None, "Messenger/Instagram 2 人未送達：old warning"),
    ("B-scheduled", "scheduled", None, "2027-01-02T03:04:05", ""),
    ("B-sending", "sending", None, None, ""),
    ("B-cancelled", "cancelled", None, "2026-12-01T00:00:00", ""),
    ("B-draft", "draft", None, None, ""),
    ("B-unknown", "paused-by-someone", None, None, ""),
]

prepare_database()
with SessionLocal() as db:
    bot = Bot(name=BOT_NAME)
    db.add(bot)
    # A user exists, so the login page shows the normal sign-in instead of the first-run setup form.
    db.add(User(email="smoke@example.test", name="Smoke", password_hash=auth.hash_password("smoke-password-1"), role="admin"))
    db.flush()
    for name, status, sent, scheduled, error in BROADCASTS:
        db.add(
            Broadcast(
                bot_id=bot.id, name=name, status=status, error=error, sent_count=1,
                message={"type": "text", "text": "x"},
                sent_at=at(sent) if sent else None, scheduled_at=at(scheduled) if scheduled else None,
            )
        )
    db.commit()
print("seeded bot", BOT_NAME)
