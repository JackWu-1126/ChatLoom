import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp()
# CHATLOOM_TEST_DATABASE_URL runs the suite against another database, e.g. a throwaway PostgreSQL.
os.environ["CHATLOOM_DATABASE_URL"] = os.environ.get("CHATLOOM_TEST_DATABASE_URL") or f"sqlite:///{os.path.join(_tmp, 'test.db')}"
os.environ["CHATLOOM_ADMIN_TOKEN"] = "test-token"
os.environ["CHATLOOM_SCHEDULER_INTERVAL"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

ADMIN = {"X-Admin-Token": "test-token"}


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture
def client():
    return TestClient(app)
