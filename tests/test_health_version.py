"""Exercise version and readiness through the actual FastAPI entry points."""

from contextlib import contextmanager

from fastapi.testclient import TestClient
import pytest

from app.core import build_info
from app.main import create_app


@pytest.fixture
def metadata_path(tmp_path, monkeypatch):
    monkeypatch.setattr(build_info, "BUILD_INFO_PATH", tmp_path / "_build_info.json")
    build_info.get_build_info.cache_clear()
    yield tmp_path / "_build_info.json"
    build_info.get_build_info.cache_clear()


@pytest.mark.parametrize(
    ("stamp", "published_identity"),
    [
        (None, {"version": "1.1.0-dev"}),
        (("", ""), {"version": "1.1.0-dev"}),
        (("", "a" * 40), {"version": "1.1.0-dev", "revision": "a" * 40}),
        (("1.1.1-rc1", "b" * 40), {"version": "1.1.1-rc1", "revision": "b" * 40}),
        (("1.1.1", ""), {"version": "1.1.1"}),
    ],
)
def test_health_and_readiness_use_same_build_identity(metadata_path, stamp, published_identity):
    if stamp is not None:
        build_info.write_build_info(*stamp)

    statements: list[str] = []

    class Connection:
        def execute(self, sql):
            statements.append(sql)
            return self

        def fetchone(self):
            return {"n": 3}

    @contextmanager
    def connection():
        yield Connection()

    client = TestClient(create_app(connection_factory=connection))
    health = client.get("/health")
    ready = client.get("/readyz")

    identity = {"service": "daep-api", **published_identity}
    assert health.status_code == ready.status_code == 200
    assert health.json() == {"status": "ok", "outbox_pending": 3, **identity}
    assert ready.json() == {"status": "ready", **identity}
    assert client.get("/openapi.json").json()["info"]["version"] == published_identity["version"]
    assert "FROM outbox" in statements[0]
    assert statements[1] == "SELECT 1"
    assert "information_schema.tables" in statements[2]


def test_readiness_still_returns_503_on_database_failure():
    @contextmanager
    def unavailable():
        raise ConnectionError("database offline")
        yield

    ready = TestClient(create_app(connection_factory=unavailable)).get("/readyz")
    assert ready.status_code == 503
    assert ready.json() == {"detail": "DAEP database readiness check failed"}


def test_build_stamp_rejects_short_revision(metadata_path):
    with pytest.raises(ValueError, match="full Git SHA"):
        build_info.write_build_info("1.1.0", "2a478d0")
    assert not metadata_path.exists()
