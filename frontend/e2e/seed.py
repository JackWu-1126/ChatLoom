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
from app.models import Bot, Broadcast, Campaign, Contact, Reward, User  # noqa: E402

BOT_NAME = "冒煙測試機器人"


def at(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


# (name, status, sent_at, scheduled_at, error); e2e/smoke.spec.ts expects exactly these.
# sent_count is 1 and progress_at is empty unless PROGRESS says otherwise.
BROADCASTS = [
    ("B-sent-now", "sent", "2026-03-04T05:06:07", None, ""),
    ("B-sent-scheduled", "sent", "2026-03-02T09:10:11", "2026-03-01T01:02:03", ""),
    ("B-failed", "failed", "2026-03-05T06:07:08", None, "boom"),
    ("B-partial", "partial", "2026-03-06T07:08:09", None, "Messenger/Instagram 1 人未送達：outside window"),
    # Rows written before the partial status existed: sent, but with a warning in error. The text must still show.
    ("B-sent-with-error", "sent", "2026-03-07T08:09:10", None, "Messenger/Instagram 2 人未送達：old warning"),
    ("B-scheduled", "scheduled", None, "2027-01-02T03:04:05", ""),
    ("B-sending", "sending", None, None, ""),
    # An interrupted send: the number is only a lower bound, and 0 must not read as "nobody received it".
    ("B-interrupted", "interrupted", None, None, "傳送途中中斷：seed note"),
    ("B-interrupted-zero", "interrupted", None, "2026-03-09T00:00:00", "傳送途中中斷：seed note"),
    # Too late when the scheduler got to it: not sent, red, and the time column shows the scheduled time.
    ("B-missed", "missed", None, "2026-03-11T00:00:00", "排程時間 2026-03-11 00:00 UTC 已過超過 24 小時（上限），沒有送出。"),
    # The same, written by the current code: the time in the text is ISO with an offset. The page shows both in local time.
    ("B-missed-iso", "missed", None, "2026-03-12T01:02:03", "排程時間 2026-03-12T01:02:03+00:00 已過超過 24 小時（上限），沒有送出。"),
    # Not missed, so the text is shown exactly as stored even though it holds an ISO time (only missed rows are converted).
    ("B-failed-iso", "failed", "2026-03-13T00:00:00", None, "boom at 2026-03-13T01:02:03+00:00 and 2026-03-13 01:02 UTC"),
    # Missed, but the times in the text cannot be read as dates: they are kept as written, never shown as "Invalid Date".
    ("B-missed-bad", "missed", None, "2026-03-14T00:00:00", "排程時間 2026-13-45T99:99:99+00:00（舊格式 2026-13-45 99:99 UTC）已過超過 24 小時（上限），沒有送出。"),
    ("B-cancelled", "cancelled", None, "2026-12-01T00:00:00", ""),
    ("B-draft", "draft", None, None, ""),
    ("B-unknown", "paused-by-someone", None, None, ""),
]

# name -> (sent_count, progress_at)
PROGRESS = {
    "B-sending": (3, "2026-03-08T09:10:11"),
    "B-interrupted": (5, "2026-03-09T10:11:12"),
    "B-interrupted-zero": (0, "2026-03-10T11:12:13"),
}

prepare_database()
with SessionLocal() as db:
    bot = Bot(name=BOT_NAME)
    db.add(bot)
    # A user exists, so the login page shows the normal sign-in instead of the first-run setup form.
    db.add(User(email="smoke@example.test", name="Smoke", password_hash=auth.hash_password("smoke-password-1"), role="admin"))
    # One WebChat visitor, so an unfiltered broadcast has an audience (WebChat needs no outside call: recording is delivering).
    db.flush()
    visitor = Contact(bot_id=bot.id, channel="webchat", external_id="smoke-visitor")
    db.add(visitor)
    # One redeem campaign with one unredeemed prize, for the 核銷 / 撤銷核銷 smoke test (the last tests of smoke.spec.ts use it).
    campaign = Campaign(bot_id=bot.id, kind="redeem", name="冒煙兌換活動", settings={})
    db.add(campaign)
    db.flush()
    db.add(Reward(bot_id=bot.id, contact_id=visitor.id, campaign_id=campaign.id, name="冒煙獎品", kind="gift", code="SMOKE-1"))
    for name, status, sent, scheduled, error in BROADCASTS:
        count, progress = PROGRESS.get(name, (1, None))
        db.add(
            Broadcast(
                bot_id=bot.id, name=name, status=status, error=error, sent_count=count,
                message={"type": "text", "text": "x"},
                sent_at=at(sent) if sent else None, scheduled_at=at(scheduled) if scheduled else None,
                progress_at=at(progress) if progress else None,
            )
        )
    db.commit()
print("seeded bot", BOT_NAME)
