import os
from pathlib import Path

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
BROADCAST_MAX_LATE_HOURS = float(os.environ.get("CHATLOOM_BROADCAST_MAX_LATE_HOURS", "24"))

# Meta Messenger Platform (Messenger and Instagram Direct). Versions expire about two years after release.
META_GRAPH_BASE = os.environ.get("CHATLOOM_META_GRAPH_BASE", "https://graph.facebook.com").rstrip("/")
META_GRAPH_VERSION = os.environ.get("CHATLOOM_META_GRAPH_VERSION", "v26.0")

# "production" refuses to start with the development defaults above.
ENV = os.environ.get("CHATLOOM_ENV", "development")


def check_production_settings() -> None:
    if ENV != "production":
        return
    problems = []
    if ADMIN_TOKEN == "dev-admin-token":
        problems.append("CHATLOOM_ADMIN_TOKEN")
    if SECRET_KEY == "dev-secret-key":
        problems.append("CHATLOOM_SECRET_KEY")
    if PUBLIC_BASE_URL.startswith("http://localhost"):
        problems.append("CHATLOOM_PUBLIC_BASE_URL")
    if problems:
        raise RuntimeError("Production needs these settings changed from their development defaults: " + ", ".join(problems))
