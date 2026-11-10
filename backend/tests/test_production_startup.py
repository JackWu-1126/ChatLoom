"""CHATLOOM_ENV=production must refuse to start with the development defaults."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app import config

BACKEND = Path(__file__).resolve().parents[1]
GOOD = {"CHATLOOM_ADMIN_TOKEN": "real-admin-token", "CHATLOOM_SECRET_KEY": "real-secret-key", "CHATLOOM_PUBLIC_BASE_URL": "https://bot.example.com"}
VARS = ("CHATLOOM_ENV", "CHATLOOM_ADMIN_TOKEN", "CHATLOOM_SECRET_KEY", "CHATLOOM_PUBLIC_BASE_URL")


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


def start_app(**env):
    """Import app.main (what uvicorn does) in a fresh process with exactly this environment."""
    base = {k: v for k, v in os.environ.items() if k not in VARS}
    base["CHATLOOM_DATABASE_URL"] = f"sqlite:///{Path(tempfile.mkdtemp(), 'startup.db').as_posix()}"
    base["CHATLOOM_SCHEDULER_INTERVAL"] = "0"
    base["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-c", "import app.main"], cwd=BACKEND, env={**base, **env}, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )


def test_importing_the_app_in_production_with_defaults_fails_to_start():
    out = start_app(CHATLOOM_ENV="production")
    assert out.returncode != 0
    assert "Production needs these settings" in out.stderr and "CHATLOOM_SECRET_KEY" in out.stderr


def test_importing_the_app_in_production_with_real_settings_starts():
    out = start_app(CHATLOOM_ENV="production", **GOOD)
    assert out.returncode == 0, out.stderr


def test_importing_the_app_in_development_with_defaults_starts():
    out = start_app()
    assert out.returncode == 0, out.stderr
