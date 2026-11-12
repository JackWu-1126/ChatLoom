"""CHATLOOM_ENV=production must refuse to start with the development defaults."""

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app import config

BACKEND = Path(__file__).resolve().parents[1]
GOOD = {"CHATLOOM_ADMIN_TOKEN": "real-admin-token", "CHATLOOM_SECRET_KEY": "real-secret-key", "CHATLOOM_PUBLIC_BASE_URL": "https://bot.example.com"}
VARS = ("CHATLOOM_ENV", "CHATLOOM_ADMIN_TOKEN", "CHATLOOM_SECRET_KEY", "CHATLOOM_PUBLIC_BASE_URL")


@pytest.fixture(autouse=True)
def fresh_db():
    """Override of conftest's per-test database reset: nothing here touches the database (the subprocesses use their own), and the reset costs about 0.3 s a test."""
    yield


def production(monkeypatch, **overrides):
    """Set the config module the way a production environment would, with overrides for single settings."""
    values = {**GOOD, **overrides}
    monkeypatch.setattr(config, "ENV", "production")
    monkeypatch.setattr(config, "ADMIN_TOKEN", values["CHATLOOM_ADMIN_TOKEN"])
    monkeypatch.setattr(config, "SECRET_KEY", values["CHATLOOM_SECRET_KEY"])
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", values["CHATLOOM_PUBLIC_BASE_URL"])


def test_production_with_real_settings_starts(monkeypatch):
    production(monkeypatch)
    config.check_production_settings()


@pytest.mark.parametrize("var,default", [
    ("CHATLOOM_ADMIN_TOKEN", "dev-admin-token"),
    ("CHATLOOM_SECRET_KEY", "dev-secret-key"),
    ("CHATLOOM_PUBLIC_BASE_URL", "http://localhost:8000"),
    ("CHATLOOM_PUBLIC_BASE_URL", "http://localhost:3000"),
    ("CHATLOOM_PUBLIC_BASE_URL", "http://localhost"),
])
def test_production_refuses_each_development_default(monkeypatch, var, default):
    production(monkeypatch, **{var: default})
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    message = str(err.value)
    assert var in message
    assert all(other not in message for other in GOOD if other != var)  # names only the offender


def test_production_names_every_bad_setting_at_once(monkeypatch):
    production(monkeypatch, CHATLOOM_ADMIN_TOKEN="dev-admin-token", CHATLOOM_SECRET_KEY="dev-secret-key", CHATLOOM_PUBLIC_BASE_URL="http://localhost:8000")
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    assert all(v in str(err.value) for v in GOOD)


def test_development_keeps_the_defaults_working(monkeypatch):
    production(monkeypatch, CHATLOOM_ADMIN_TOKEN="dev-admin-token", CHATLOOM_SECRET_KEY="dev-secret-key", CHATLOOM_PUBLIC_BASE_URL="http://localhost:8000")
    monkeypatch.setattr(config, "ENV", "development")
    config.check_production_settings()


LOCAL_URLS = [
    "http://localhost", "http://localhost:8000", "https://localhost", "https://localhost:8443", "http://LOCALHOST:8000", "https://LocalHost/",
    "http://127.0.0.1", "http://127.0.0.1:8000", "https://127.0.0.1", "http://[::1]", "http://[::1]:8000", "https://[::1]:8443",
    # all of 127.0.0.0/8
    "http://127.0.0.2", "http://127.255.255.254:8000",
    # inet_aton shorthand: short forms, one integer, hex, octal, mixed
    "http://127.1", "http://127.0.1", "http://2130706433", "http://0x7f.0.0.1", "http://0177.0.0.1", "http://0x7f000001", "http://127.0x0.0.1:8000",
    # unspecified
    "http://0.0.0.0", "http://0.0.0.0:8000", "http://0", "http://[::]", "http://[::]:8000",
    # IPv6 spellings of ::1 and IPv4-mapped loopback
    "http://[0:0:0:0:0:0:0:1]", "http://[0000:0000:0000:0000:0000:0000:0000:0001]:8000", "http://[::ffff:127.0.0.1]", "http://[::ffff:7f00:1]", "http://[::ffff:0.0.0.0]",
    # trailing dot
    "http://localhost.", "https://localhost.:8443", "http://127.0.0.1.", "http://127.1.:8000",
    # no scheme
    "localhost", "localhost:8000", "127.0.0.1:8000", "127.0.0.1", "[::1]:8000", "LOCALHOST:8000", "2130706433:8000",
    # scheme-relative, "://" only inside the query, surrounding spaces
    "//localhost", "//localhost:8000", "//127.0.0.1:8000", "localhost:8000/?next=http://x", "127.0.0.1:8000/cb?u=https://a.b", "http://localhost ", " localhost:8000", "\thttp://127.0.0.1\n",
]


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_production_refuses_every_form_of_a_local_public_url(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    assert "CHATLOOM_PUBLIC_BASE_URL" in str(err.value)


@pytest.mark.parametrize("url", [
    "http://[::1", "https://[localhost]:8000",
    "http://[2001:db8::1] ", "http://[v1.x] ", "http://[fe80::1%25eth0] ", "ftp://[2001:db8::1] ", "ws://[2001:db8::1] ", "//[2001:db8::1] ", "http://user:pw@[2001:db8::1] ",
])
def test_production_refuses_a_public_url_that_cannot_be_read(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    assert "CHATLOOM_PUBLIC_BASE_URL" in str(err.value)


@pytest.mark.parametrize("url", [
    "https://bot.example.com", "https://localhost.example.com", "http://localhost.example.com:8000", "https://127.0.0.1.example.com", "https://mylocalhost.com", "https://[2001:db8::1]:8443",
    "https://商店.tw", "https://xn--fiq228c.tw", "https://xn--fiq228c.tw:8443/chatloom", "https://bot.example.com/chatloom?x=1", "https://bot.example.com:8443/a/b?next=http://localhost",
    "https://127.example.com", "https://1password.example.com", "https://0x7f.example.com", "https://203.0.113.5", "https://203.0.113.5:8443/chatloom",
    "https://localhost-app.example.com", "https://app.localhost.example.com", "https://notlocalhost.com", "https://localhost.com", "https://a.localhost.example.com:8443/x?y=1",
    "bot.example.com", "bot.example.com:8443", "bot.example.com:8443/cb?next=http://x", "https://[::ffff:203.0.113.5]", "https://127.0.0.256", "https://127.256.0.1", "https://127.0.0.0.1", "https://0xzz.example.com", "https://128.0.0.1", "https://126.255.255.255", "https://1.1.1.1",
])
def test_production_accepts_real_domains_that_only_look_local(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    config.check_production_settings()


LOCALHOST_SUBDOMAIN_URLS = [
    "https://app.localhost", "http://app.localhost:8000", "app.localhost", "app.localhost:8000/x", "//app.localhost", "https://APP.LOCALHOST", "https://App.LocalHost:8443/a?b=1",
    "https://a.b.localhost", "https://a.b.localhost.", "a.b.localhost.:8000", "http://.localhost", "https://xn--fiq228c.localhost", "https://商店.localhost",
]
HOSTLESS_URLS = [
    "", "   ", "\t\n", "https://", "http://", "/path", "?x=1", "http:///x", "https:///a/b?c=1", "///x", "#frag", ":8000", "http://:8000",
    # a host that is only dots
    "http://./", "http://../", "http://.", "http://...:8000/x", ".", "..:8000",
]


@pytest.mark.parametrize("url", LOCALHOST_SUBDOMAIN_URLS)
def test_production_refuses_localhost_subdomains(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    assert "CHATLOOM_PUBLIC_BASE_URL" in str(err.value)


@pytest.mark.parametrize("url", HOSTLESS_URLS)
def test_production_refuses_a_public_url_without_a_host(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    assert "CHATLOOM_PUBLIC_BASE_URL" in str(err.value)


@pytest.mark.parametrize("url", ["https://mylocalhost.com", "https://notlocalhost.com", "https://xlocalhost", "http://mylocalhost:8000", "mylocalhost.com", "https://localhost-app.example.com"])
def test_production_accepts_names_that_only_end_in_the_letters_localhost(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    config.check_production_settings()


@pytest.mark.parametrize("url", LOCAL_URLS + LOCALHOST_SUBDOMAIN_URLS + HOSTLESS_URLS)
def test_development_accepts_local_urls(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    monkeypatch.setattr(config, "ENV", "development")
    config.check_production_settings()


@pytest.mark.parametrize("raw", ["production", "Production", "PRODUCTION", " production ", "\tProduction\n", "  PRODUCTION"])
def test_environment_name_ignores_case_and_surrounding_spaces(raw):
    assert config.normalize_env(raw) == "production"


@pytest.mark.parametrize("raw", ["development", " Development ", "", "prod", "production2", "pro duction"])
def test_other_environment_names_are_not_production(raw):
    assert config.normalize_env(raw) != "production"


def start_app(**env):
    """Import app.main (what uvicorn does) in a fresh process with exactly this environment."""
    base = {k: v for k, v in os.environ.items() if k not in VARS}
    base["CHATLOOM_DATABASE_URL"] = f"sqlite:///{Path(tempfile.mkdtemp(), 'startup.db').as_posix()}"
    base["CHATLOOM_SCHEDULER_INTERVAL"] = "0"
    base["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-c", "import app.main"], cwd=BACKEND, env={**base, **env}, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )


@pytest.fixture(scope="module")
def started():
    """Start the app in four fresh processes at once (importing app.main is what takes the time); the tests below read the results."""
    scenarios = {
        "production_defaults": dict(CHATLOOM_ENV="production"),
        "production_real": dict(CHATLOOM_ENV="production", **GOOD),
        "development": {},
        "production_spelled_oddly": dict(CHATLOOM_ENV=" Production "),
    }
    with ThreadPoolExecutor(len(scenarios)) as pool:
        futures = {name: pool.submit(start_app, **env) for name, env in scenarios.items()}
        return {name: f.result() for name, f in futures.items()}


def test_importing_the_app_in_production_with_defaults_fails_to_start(started):
    out = started["production_defaults"]
    assert out.returncode != 0
    assert "Production needs these settings" in out.stderr and "CHATLOOM_SECRET_KEY" in out.stderr


def test_importing_the_app_with_the_environment_name_in_another_case_and_with_spaces_fails_to_start(started):
    out = started["production_spelled_oddly"]
    assert out.returncode != 0
    assert "Production needs these settings" in out.stderr and "CHATLOOM_SECRET_KEY" in out.stderr


def test_importing_the_app_in_production_with_real_settings_starts(started):
    out = started["production_real"]
    assert out.returncode == 0, out.stderr


def test_importing_the_app_in_development_with_defaults_starts(started):
    out = started["development"]
    assert out.returncode == 0, out.stderr
