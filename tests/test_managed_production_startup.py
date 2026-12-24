"""Production-managed startup contract. Runtime regression is explicitly opt-in."""
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import psycopg
import pytest


def test_development_lifespan_keeps_existing_bootstrap(monkeypatch):
    from app.core.lifespan import build_lifespan
    calls = []
    async def enter():
        async with build_lifespan(lambda: calls.append("bootstrap"))(object()):
            assert calls == ["bootstrap"]
    monkeypatch.delenv("DAEP_SCHEMA_MANAGED_BY_MIGRATIONS", raising=False)
    asyncio.run(enter())
    monkeypatch.setenv("DAEP_SCHEMA_MANAGED_BY_MIGRATIONS", "invalid")
    with pytest.raises(RuntimeError, match="Invalid DAEP_SCHEMA_MANAGED"):
        asyncio.run(enter())
    assert calls == ["bootstrap"]


@pytest.mark.parametrize("overrides", [
    {"server_address": None}, {"server_port": None},
    {"rolcreatedb": True}, {"rolcreaterole": True}, {"rolreplication": True},
    {"schema_owner_member": True},
])
def test_managed_database_identity_requires_tcp_and_restricted_roles(overrides):
    from app.core.managed_schema import _database_identity, ManagedSchemaError

    baseline = {"database_name": "daep", "server_address": "127.0.0.1", "server_port": 5432,
                "login_role": "daep_runtime", "rolcanlogin": True, "rolsuper": False,
                "rolbypassrls": False, "schema_create": False, "internal_service": False,
                "rolcreatedb": False, "rolcreaterole": False, "rolreplication": False,
                "schema_owner_member": False}

    class Connection:
        def execute(self, sql):
            return self
        def fetchone(self):
            return {**baseline, **overrides}

    with pytest.raises(ManagedSchemaError):
        _database_identity(Connection(), "daep_runtime", False)


@pytest.mark.skipif(os.getenv("DAEP_RUN_MANAGED_SCHEMA_RUNTIME") != "1",
                    reason="requires isolated migrated and finalized actual production-role database")
def test_real_runtime_startup_does_not_reseed_and_rejects_schema_drift(tmp_path, monkeypatch):
    # Bootstrap/migration DSN is explicitly supplied ONLY to the test for
    # snapshot comparisons and controlled evidence-negative cases. It must
    # never be passed to the running API process.
    bootstrap_url = os.environ["DAEP_MANAGED_SCHEMA_TEST_BOOTSTRAP_URL"]
    password = os.environ["DAEP_BOOTSTRAP_ADMIN_PASSWORD"]
    monkeypatch.setenv("DAEP_SCHEMA_MANAGED_BY_MIGRATIONS", "true")
    env = dict(os.environ)
    env.pop("DAEP_MANAGED_SCHEMA_TEST_BOOTSTRAP_URL", None)
    env.pop("DAEP_BOOTSTRAP_ADMIN_PASSWORD", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    root = Path(__file__).resolve().parents[1]

    def snapshot():
        # Only compare row identities/xmin, not credentials. PostgreSQL xmin
        # changes on an UPDATE even when the values are unchanged.
        with psycopg.connect(bootstrap_url) as db:
            rows={}
            for table,order in [("members","id"),("tenants","id"),("projects","id"),
                                ("schema_meta","key"),("schema_migrations","version"),("events","id")]:
                rows[table]=db.execute(f"SELECT xmin::text,{order} FROM public.{table} ORDER BY {order}").fetchall()
            rows["relations"]=db.execute("""SELECT cl.oid,cl.relname,cl.relowner,cl.relacl::text
                FROM pg_class cl JOIN pg_namespace ns ON ns.oid=cl.relnamespace
                WHERE ns.nspname='public' ORDER BY cl.oid""").fetchall()
            return rows

    @contextmanager
    def server(label, *, expect_ready=True):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        endpoint=f"http://127.0.0.1:{port}"
        log=tmp_path/(label+".log")
        with log.open("w") as out:
            process=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app",
                                      "--host","127.0.0.1","--port",str(port)],cwd=root,env=env,
                                      stdout=out,stderr=subprocess.STDOUT)
            try:
                ready=False
                with httpx.Client(base_url=endpoint,trust_env=False,timeout=2) as client:
                    deadline=time.monotonic()+20
                    while time.monotonic()<deadline and process.poll() is None:
                        try:
                            response=client.get("/readyz")
                            if response.status_code==200:
                                ready=True
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(.1)
                    if expect_ready:
                        assert ready, log.read_text()[-1500:]
                        yield client
                    else:
                        assert not ready and process.poll() not in (None,0), log.read_text()[-1500:]
                        assert "Production" in log.read_text()
                        yield None
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=15)

    with psycopg.connect(bootstrap_url) as c:
        head=c.execute("SELECT version_num FROM public.alembic_version").fetchone()[0]
    before=snapshot()
    with server("initial") as api:
        assert snapshot()==before, "managed startup changed existing rows or schema"
        response=api.post("/api/v1/auth/login",json={"username":"admin","password":password})
        assert response.status_code==200, response.text
        token=response.json()["access_token"]
        headers={"Authorization":"Bearer "+token}
        me=api.get("/api/v1/me",headers=headers)
        assert me.status_code==200 and me.json()["role"]=="admin"
        assert api.post("/api/v1/auth/logout",headers=headers).status_code==200
    after_logout=snapshot()
    with server("after-logout") as api:
        assert snapshot()==after_logout, "startup must not reset the legitimately revoked admin token"
        assert api.get("/health").status_code==200
        assert api.get("/api/v1/me",headers=headers).status_code==401
    # Intentionally simulate not-migrated/wrong-version state ONLY in this
    # isolated test database and restore it even if a subprocess assertion fails.
    with psycopg.connect(bootstrap_url) as c:
        c.execute("UPDATE public.alembic_version SET version_num='test-invalid-revision'")
    try:
        with server("wrong-revision",expect_ready=False):
            pass
    finally:
        with psycopg.connect(bootstrap_url) as c:
            c.execute("UPDATE public.alembic_version SET version_num=%s",(head,))
    with psycopg.connect(bootstrap_url) as c:
        c.execute("ALTER TABLE public.alembic_version RENAME TO managed_schema_test_saved_version")
    try:
        with server("missing-revision",expect_ready=False):
            pass
    finally:
        with psycopg.connect(bootstrap_url) as c:
            c.execute("ALTER TABLE public.managed_schema_test_saved_version RENAME TO alembic_version")
