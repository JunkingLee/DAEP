from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_local_compose_wires_bootstrap_admin_password():
    compose = (ROOT / "docker-compose.rc8.yaml").read_text(encoding="utf-8")
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "LOCAL_DEVELOPMENT.md").read_text(encoding="utf-8")
    assert "DAEP_BOOTSTRAP_ADMIN_PASSWORD: ${DAEP_BOOTSTRAP_ADMIN_PASSWORD:?Set DAEP_BOOTSTRAP_ADMIN_PASSWORD}" in compose
    assert "DAEP_BOOTSTRAP_ADMIN_PASSWORD=" in env
    assert "用户名：`admin`" in guide
    assert "首次 Web 管理员登录密码" in guide


def test_local_compose_uses_explicit_local_privileged_database_url():
    compose = (ROOT / "docker-compose.rc8.yaml").read_text(encoding="utf-8")
    assert "DAEP_PRIVILEGED_DATABASE_URL: postgresql://daep:${DAEP_POSTGRES_PASSWORD}@postgres:5432/daep" in compose
    assert "Local-only RC8 profile" in compose
