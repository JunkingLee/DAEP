"""Real ASGI requests against PostgreSQL; source peers come from the ASGI transport."""
import asyncio
import hashlib
import json
import os
from uuid import uuid4

import httpx
import pytest

from app.api.auth import registration
from app.core.database.connection import conn
from app.core.database.context import _service_ctx
from tests.api_support import ADMIN, app, client

CONFIG = "/api/v1/auth/registration-config"
REGISTER = "/api/v1/auth/register"
PASSWORD = "local-fixture-passphrase-only"


async def _request(method, path, *, peer="10.23.4.8", headers=None, body=None):
    transport = httpx.ASGITransport(app=app, client=(peer, 51234))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        return await c.request(method, path, headers=headers, json=body)


def req(method, path, **kwargs):
    return asyncio.run(_request(method, path, **kwargs))


def values():
    return {"name": "本地测试用户", "username": "reg-" + uuid4().hex[:12], "password": PASSWORD}


@pytest.fixture
def registration_env(monkeypatch):
    for key in ("ENABLED", "TENANT", "MODE", "CLIENT_CIDRS", "TRUSTED_PROXIES"):
        monkeypatch.delenv("DAEP_SELF_REGISTRATION_" + key, raising=False)
    def enable(tenant="tenant-default", mode="direct", proxies=""):
        monkeypatch.setenv("DAEP_SELF_REGISTRATION_ENABLED", "true")
        monkeypatch.setenv("DAEP_SELF_REGISTRATION_TENANT", tenant)
        monkeypatch.setenv("DAEP_SELF_REGISTRATION_MODE", mode)
        monkeypatch.setenv("DAEP_SELF_REGISTRATION_CLIENT_CIDRS", "10.23.4.0/24")
        monkeypatch.setenv("DAEP_SELF_REGISTRATION_TRUSTED_PROXIES", proxies)
    with registration.registration_db(conn) as c:
        c.execute("DELETE FROM self_registration_limits")
    yield enable
    with registration.registration_db(conn) as c:
        c.execute("DELETE FROM self_registration_limits")


def test_network_disabled_public_and_forged_proxy(registration_env):
    body = values()
    assert req("GET", CONFIG).json() == {"enabled": False}
    assert req("POST", REGISTER, body=body).status_code == 403
    registration_env()
    assert req("GET", CONFIG).json() == {"enabled": True}
    for headers in ({}, {"x-forwarded-for": "10.23.4.8"},
                    {"X-DAEP-Client-IP": "10.23.4.8"}, {"Forwarded": "for=10.23.4.8"}):
        assert req("POST", REGISTER, peer="203.0.113.5", headers=headers, body=body).status_code == 403
    assert req("POST", REGISTER, headers={"x-forwarded-for": "10.23.4.8"}, body=body).status_code == 403
    registration_env(mode="proxy", proxies="127.0.0.1")
    for peer, headers in [
        ("127.0.0.1", {}), ("127.0.0.1", {"x-daep-client-ip":"203.0.113.5"}),
        ("127.0.0.1", {"x-daep-client-ip":"10.23.4.8, 203.0.113.5"}),
        ("127.0.0.1", {"x-daep-client-ip":"10.23.4.8","x-forwarded-for":"203.0.113.5"}),
        ("10.23.4.8", {"x-daep-client-ip":"10.23.4.8"}),
    ]:
        assert req("GET", CONFIG, peer=peer, headers=headers).json() == {"enabled":False}
        assert req("POST", REGISTER, peer=peer, headers=headers, body=body).status_code == 403
    headers = {"x-daep-client-ip":"10.23.4.8"}
    assert req("GET", CONFIG, peer="127.0.0.1",headers=headers).json() == {"enabled":True}
    assert req("POST", REGISTER, peer="127.0.0.1", headers=headers,body=body).status_code == 201
    registration_env(tenant="nonexistent-tenant")
    assert req("GET", CONFIG).json() == {"enabled":False}
    assert req("POST", REGISTER, body=values()).status_code == 403


def test_registration_fixed_tenant_role_secrets_and_existing_login(registration_env, monkeypatch):
    tenant_response=client.post("/api/v1/tenants", headers=ADMIN, json={"name":"Intranet target "+uuid4().hex[:8]})
    assert tenant_response.status_code==200, tenant_response.text
    tenant=tenant_response.json()["id"]
    registration_env(tenant=tenant)
    monkeypatch.setattr(registration,"_PER_SOURCE",20)
    body=values()
    for field,val in [("role","admin"),("tenant_id","tenant-default"),("project_id","secret"),
                      ("token","owned"),("agent_id","owned"),("admin",True)]:
        bad=req("POST",REGISTER,body={**body,field:val})
        assert bad.status_code==422 and PASSWORD not in bad.text
    wrong=req("POST",REGISTER,body={**body,"password":"short"})
    assert wrong.status_code==422 and "short" not in wrong.text
    created=req("POST",REGISTER,body={**body,"username":" "+body["username"].upper()+" "})
    assert created.status_code==201 and created.json()=={"registered":True,"username":body["username"]}
    assert created.headers["cache-control"]=="private, no-store"
    with registration.registration_db(conn) as c:
        row=c.execute("SELECT * FROM members WHERE username=?",(body["username"],)).fetchone()
        mid=row["id"]
        assert row["role"]=="member" and row["tenant_id"]==tenant and row["token_status"]=="REVOKED"
        assert PASSWORD not in row["password_hash"] and row["password_hash"].startswith("pbkdf2_sha256$")
        assert not c.execute("SELECT 1 FROM project_members WHERE member_id=?",(mid,)).fetchone()
        assert not c.execute("SELECT 1 FROM agents WHERE owner_member_id=?",(mid,)).fetchone()
        event=c.execute("SELECT actor_member_id,tenant_id,payload FROM events WHERE event_type='member.account.self_registered' AND payload::jsonb->>'member_id'=?",(mid,)).fetchone()
        assert event["actor_member_id"] is None and event["tenant_id"]==tenant
        assert json.loads(event["payload"])=={"member_id":mid,"role":"member","creation_mode":"INTRANET_SELF_SERVICE","actor_type":"SYSTEM"}
    login=client.post("/api/v1/auth/login",json={"username":body["username"],"password":PASSWORD})
    assert login.status_code==200, login.text
    h={"Authorization":"Bearer "+login.json()["access_token"]}
    me=client.get("/api/v1/me",headers=h)
    assert me.status_code==200 and me.json()["role"]=="member" and me.json()["id"]==mid
    assert client.get("/api/v1/projects",headers=h).json()==[]
    assert client.post("/api/v1/members",headers=h,json={"name":"Attempt admin"}).status_code==403
    registration_env(tenant="tenant-default")
    assert req("POST",REGISTER,body=body).status_code==409
    prior=client.post("/api/v1/members",headers=ADMIN,json={"name":"Old admin creation","username":"existing-"+uuid4().hex[:10],"password":PASSWORD,"role":"manager"})
    assert prior.status_code==200, prior.text
    assert client.post("/api/v1/auth/login",json={"username":prior.json()["username"],"password":PASSWORD}).status_code==200


def test_two_concurrent_registrations_and_rate_limit(registration_env, monkeypatch):
    registration_env()
    body=values()
    async def concurrent():
        return await asyncio.gather(*[_request("POST",REGISTER,body=body) for _ in range(2)])
    responses=asyncio.run(concurrent())
    assert sorted(r.status_code for r in responses)==[201,409]
    with registration.registration_db(conn) as c:
        rows=c.execute("SELECT id FROM members WHERE username=?",(body["username"],)).fetchall()
        assert len(rows)==1
        audit=c.execute("SELECT count(*) AS n FROM events WHERE event_type='member.account.self_registered' AND payload::jsonb->>'member_id'=?",(rows[0]["id"],)).fetchone()
        assert audit["n"]==1
        # Preseed current AND following window to keep the limit assertion
        # deterministic at the exact minute boundary, without sleeping.
        c.execute("DELETE FROM self_registration_limits")
        now=c.execute("SELECT floor(extract(epoch FROM clock_timestamp())/60)::bigint AS n").fetchone()["n"]
        for bucket in (now,now+1):
            key=registration.hmac.new(os.environ["DAEP_ADMIN_TOKEN"].encode(),b"10.23.4.8",hashlib.sha256).hexdigest()
            c.execute("INSERT INTO self_registration_limits VALUES(?,?,?)",(bucket,key,registration._PER_SOURCE))
    limited=req("POST",REGISTER,body=values())
    assert limited.status_code==429 and limited.headers["retry-after"]=="60"
    with registration.registration_db(conn) as c:
        c.execute("DELETE FROM self_registration_limits")
        now=c.execute("SELECT floor(extract(epoch FROM clock_timestamp())/60)::bigint AS n").fetchone()["n"]
        for bucket in (now,now+1):
            c.execute("INSERT INTO self_registration_limits VALUES(?,?,?)",(bucket,"global",registration._GLOBAL))
    assert req("POST",REGISTER,peer="10.23.4.99",body=values()).status_code==429
