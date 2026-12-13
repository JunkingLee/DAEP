"""Contract tests for database initialization dependency boundaries."""
import pytest
from app.core.database.context import _service_ctx
from app.core.database.initialization import build_database_initializer

def _initializer(admin_token="x" * 40):
    return build_database_initializer(
        conn=lambda: pytest.fail("database connection must not be opened for invalid token"),
        now=lambda: "2026-12-13T00:00:00+00:00",
        hash_password=lambda value: "hashed:" + value,
        admin_token=admin_token,
        service_ctx=_service_ctx,
    )

def test_init_rejects_missing_default_and_short_admin_tokens():
    for token in ("", "change-me-before-use", "short"):
        init, _ = _initializer(token)
        with pytest.raises(RuntimeError, match="DAEP_ADMIN_TOKEN"):
            init()

def test_bootstrap_restores_service_context_when_initialization_fails():
    _, bootstrap = _initializer("short")
    assert _service_ctx.get() is False
    with pytest.raises(RuntimeError, match="DAEP_ADMIN_TOKEN"):
        bootstrap()
    assert _service_ctx.get() is False
