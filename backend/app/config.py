import ipaddress
import os
import re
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


def _inet_aton(host: str) -> int | None:
    """Parse an IPv4 address the way inet_aton does (1-4 parts; decimal, 0x hex or 0-prefixed octal; the last part fills the remaining bytes). None when any part is not a number."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    values = []
    for part in parts:
        if re.fullmatch(r"0[xX][0-9a-fA-F]+", part):
            values.append(int(part, 16))
        elif re.fullmatch(r"0[0-7]*", part):
            values.append(int(part, 8))
        elif re.fullmatch(r"[1-9][0-9]*", part):
            values.append(int(part))
        else:
            return None
    *head, last = values
    if any(v > 255 for v in head) or last >= 256 ** (5 - len(parts)):
        return None
    result = last
    for i, v in enumerate(head):
        result |= v << (8 * (3 - i))
    return result


def _parse_ip(host: str):
    """IPv4Address / IPv6Address for a numeric host, None for a name (including non-ASCII domains, which ipaddress rejects with ValueError)."""
    packed = _inet_aton(host)
    if packed is not None:
        return ipaddress.IPv4Address(packed)
    try:
        return ipaddress.ip_address(host)
    except ValueError:  # not an IP: an ordinary domain name
        return None


def is_local_or_hostless_url(url: str) -> bool:
    """True when the url cannot be a public address: the host is localhost, any *.localhost name (RFC 6761 resolves them to this machine), or a loopback/unspecified address in any spelling (127.0.0.0/8, inet_aton shorthand such as 127.1, 2130706433, 0x7f.0.0.1, 0177.0.0.1, 0.0.0.0, [::], [::1] long forms, [::ffff:127.0.0.1]); a trailing dot, case, scheme, port and path make no difference. Also True when there is no host at all (empty, spaces, "https://", "/path", "?x=1", "http:///x", or a host that is only dots such as "http://./"). Names like localhost.example.com and mylocalhost.com are not matched."""
    _ = urlparse(url).hostname  # parse the raw text once so a malformed one (e.g. "http://[2001:db8::1] ") still raises ValueError, as before the strip below
    url = url.strip()
    if not urlparse(url).netloc:
        if url.startswith("//") or re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", url):
            return True  # "https://", "http:///x": an empty authority, no host
        url = "//" + url  # "localhost:8000" would otherwise parse "localhost" as a scheme; urls that already have a host ("http://...", "//...") are left alone
    host = urlparse(url).hostname  # lower-cased, brackets of [::1] removed; ValueError for a malformed address such as "http://[::1"
    if host is None:
        return True  # "", "/path", "?x=1": no host
    host = host.rstrip(".")
    if not host:
        return True  # "http://./", "http://../": only dots
    if host == "localhost":
        return True
    if host.endswith(".localhost"):
        return True
    ip = _parse_ip(host)
    if ip is None:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:  # some Python releases before 3.13 report is_loopback False for these (3.12.10 already says True); kept for the older ones
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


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
        local = is_local_or_hostless_url(PUBLIC_BASE_URL)
    except ValueError:  # cannot be read as an address at all
        local = True
    if local:
        problems.append("CHATLOOM_PUBLIC_BASE_URL")
    if problems:
        raise RuntimeError("Production needs these settings changed from their development defaults: " + ", ".join(problems))

# Inbound webhook de-duplication (dedup.py): how many days a handled event key is remembered. LINE and Meta redeliver
# an event for a short while only, so a week is generous. Valid: a finite number > 0 (at most 36500). An invalid value stops startup.
def _webhook_dedup_days() -> float:
    name = "CHATLOOM_WEBHOOK_DEDUP_DAYS"
    raw = os.environ.get(name, "7")
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name}={raw!r} is not a number; it must be a finite number of days greater than 0") from None
    if not (0 < value <= 36500):  # also rejects nan, 0, negatives, inf; the cap keeps `now - timedelta` from overflowing
        raise ValueError(f"{name}={raw!r} is out of range; it must be a finite number of days greater than 0 (at most 36500)")
    return value


WEBHOOK_DEDUP_DAYS = _webhook_dedup_days()
