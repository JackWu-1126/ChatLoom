import os
from pathlib import Path
from urllib.parse import urlparse

PRODUCT_NAME = "ChatLoom"

BASE_DIR = Path(__file__).resolve().parent.parent

DATABASE_URL = os.environ.get("CHATLOOM_DATABASE_URL", f"sqlite:///{BASE_DIR / 'chatloom.db'}")

# Required on every /api/admin request. Change it before exposing the server (e.g. via ngrok for LINE).
ADMIN_TOKEN = os.environ.get("CHATLOOM_ADMIN_TOKEN", "dev-admin-token")

# Public URL that LINE can reach; used to display the webhook URL in the dashboard.
PUBLIC_BASE_URL = os.environ.get("CHATLOOM_PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

LINE_API_BASE = os.environ.get("CHATLOOM_LINE_API_BASE", "https://api.line.me")

# Used when a bot's AI settings leave the model empty. The API key comes from ANTHROPIC_API_KEY unless a bot sets its own.
AI_DEFAULT_MODEL = os.environ.get("CHATLOOM_AI_MODEL", "claude-sonnet-5-5")

# Signs the links that identify a contact on campaign pages. Change it before going public.
SECRET_KEY = os.environ.get("CHATLOOM_SECRET_KEY", "dev-secret-key")

# Daily limits (draws per day, check-ins) reset at local midnight. Taiwan is UTC+8.
UTC_OFFSET_HOURS = int(os.environ.get("CHATLOOM_UTC_OFFSET_HOURS", "8"))

# Background scheduler for journeys (seconds between ticks). 0 disables it, e.g. in tests.
SCHEDULER_INTERVAL = int(os.environ.get("CHATLOOM_SCHEDULER_INTERVAL", "15"))

# A scheduled broadcast whose time passed more than this many hours ago is not sent; it becomes "missed" (see broadcasts.py).
# Valid: a finite number > 0 and <= 87600 (10 years). 0 does NOT mean "no limit": the scheduler runs every few seconds, so
# nearly every broadcast is a little late and a limit of 0 would turn all of them into "missed"; a negative value does
# the same to broadcasts that are not due yet. The maximum keeps `now - timedelta(hours=...)` far from OverflowError
# (datetime.min is about 2000 years back) while being longer than any sensible outage. The minimum (1 minute) is longer than
# the scheduler's interval, so a tiny positive value such as 1e-9 cannot silently turn nearly every broadcast into "missed".
# An invalid value stops startup.
BROADCAST_MAX_LATE_HOURS_MAX = 87600.0
BROADCAST_MAX_LATE_HOURS_MIN = 1 / 60  # 1 minute


def _max_late_hours() -> float:
    name = "CHATLOOM_BROADCAST_MAX_LATE_HOURS"
    raw = os.environ.get(name, "24")
    rule = (
        f"must be a finite number of hours greater than 0, from 1 minute ({BROADCAST_MAX_LATE_HOURS_MIN:g} hours) "
        f"to {BROADCAST_MAX_LATE_HOURS_MAX:g} (0 does not disable the limit)"
    )
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name}={raw!r} is not a number; it {rule}") from None
    if not (BROADCAST_MAX_LATE_HOURS_MIN <= value <= BROADCAST_MAX_LATE_HOURS_MAX):  # also rejects nan, 0, negatives, inf
        raise ValueError(f"{name}={raw!r} is out of range; it {rule}")
    return value


BROADCAST_MAX_LATE_HOURS = _max_late_hours()

# Meta Messenger Platform (Messenger and Instagram Direct). Versions expire about two years after release.
META_GRAPH_BASE = os.environ.get("CHATLOOM_META_GRAPH_BASE", "https://graph.facebook.com").rstrip("/")
META_GRAPH_VERSION = os.environ.get("CHATLOOM_META_GRAPH_VERSION", "v26.0")


def normalize_env(raw: str) -> str:
    """Case and surrounding spaces do not matter: " Production " is production."""
    return raw.strip().lower()


def is_local_url(url: str) -> bool:
    """True when the host is localhost, 127.0.0.1 or ::1, with any scheme or port (and not a name like localhost.example.com)."""
    host = urlparse(url).hostname  # lower-cased, brackets of [::1] removed; ValueError for a malformed address such as "http://[::1"
    return host in ("localhost", "127.0.0.1", "::1")


# "production" refuses to start with the development defaults above.
ENV = normalize_env(os.environ.get("CHATLOOM_ENV", "development"))


def check_production_settings() -> None:
    if ENV != "production":
        return
    problems = []
    if ADMIN_TOKEN == "dev-admin-token":
        problems.append("CHATLOOM_ADMIN_TOKEN")
    if SECRET_KEY == "dev-secret-key":
        problems.append("CHATLOOM_SECRET_KEY")
    try:
        local = is_local_url(PUBLIC_BASE_URL)
    except ValueError:  # cannot be read as an address at all
        local = True
    if local:
        problems.append("CHATLOOM_PUBLIC_BASE_URL")
    if problems:
        raise RuntimeError("Production needs these settings changed from their development defaults: " + ", ".join(problems))
