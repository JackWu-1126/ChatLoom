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
]


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_production_refuses_every_form_of_a_local_public_url(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    assert "CHATLOOM_PUBLIC_BASE_URL" in str(err.value)


@pytest.mark.parametrize("url", ["http://[::1", "https://[localhost]:8000"])
def test_production_refuses_a_public_url_that_cannot_be_read(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    with pytest.raises(RuntimeError) as err:
        config.check_production_settings()
    assert "CHATLOOM_PUBLIC_BASE_URL" in str(err.value)


@pytest.mark.parametrize("url", [
    "https://bot.example.com", "https://localhost.example.com", "http://localhost.example.com:8000", "https://127.0.0.1.example.com", "https://mylocalhost.com", "https://[2001:db8::1]:8443",
])
def test_production_accepts_real_domains_that_only_look_local(monkeypatch, url):
    production(monkeypatch, CHATLOOM_PUBLIC_BASE_URL=url)
    config.check_production_settings()


@pytest.mark.parametrize("url", LOCAL_URLS)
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
