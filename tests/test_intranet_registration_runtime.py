"""Opt-in production-role acceptance; no implicit schema initialization on import.

Provision an isolated PostgreSQL DB with bootstrap credentials, then alembic
upgrade head and deploy/postgres/finalize-roles.py before setting runtime DSNs.
DAEP_RUN_INTRANET_RUNTIME=1 pytest -q tests/test_intranet_registration_runtime.py
"""
import asyncio
import json
import os
from uuid import uuid4

import httpx
import psycopg
import pytest

if os.environ.get("DAEP_RUN_INTRANET_RUNTIME") != "1":
    pytest.skip("requires migrated production-role database", allow_module_level=True)

from app.api.auth.registration import registration_db
from app.core.database.connection import conn
from app.main import app  # deliberately not tests.api_support (which calls init())
from fastapi.testclient import TestClient


def test_registration_and_login_with_production_roles(monkeypatch):
    runtime_url = os.environ["DATABASE_URL"]
    privileged_url = os.environ["DAEP_PRIVILEGED_DATABASE_URL"]
    with psycopg.connect(runtime_url) as c:
        role = c.execute("""SELECT session_user,rolsuper,rolbypassrls,rolcanlogin,
            pg_has_role(session_user,'daep_privileged','member')
            FROM pg_roles WHERE rolname=session_user""").fetchone()
        assert role == ("daep_runtime", False, False, True, False), role
        assert not c.execute("""SELECT has_schema_privilege(session_user,'public','CREATE')
            OR has_table_privilege(session_user,'public.self_registration_limits','SELECT,INSERT,UPDATE,DELETE')""").fetchone()[0]
        assert c.execute("""SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
            WHERE oid='public.self_registration_limits'::regclass""").fetchone()[0]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT * FROM public.self_registration_limits").fetchall()
        c.rollback()
        assert c.execute("SELECT count(*) FROM members").fetchone()[0] == 0
    with psycopg.connect(privileged_url) as c:
        role=c.execute("""SELECT session_user,rolsuper,rolbypassrls,rolcanlogin,
            pg_has_role(session_user,'daep_privileged','member')
            FROM pg_roles WHERE rolname=session_user""").fetchone()
        assert role==("daep_privileged_login",False,False,True,True), role
        assert c.execute("""SELECT bool_and(has_table_privilege(session_user,'public.self_registration_limits',p))
            FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE']) AS x(p)""").fetchone()[0]
    # Real test role DSNs are passed to app.main by the caller before import.
    client=TestClient(app)
    admin={"Authorization":"Bearer "+os.environ["DAEP_ADMIN_TOKEN"]}
    suffix=uuid4().hex[:12]
    tenant=client.post("/api/v1/tenants",headers=admin,json={"name":"Runtime registration "+suffix})
    assert tenant.status_code==200,tenant.text
    tid=tenant.json()["id"]
    username="runtime-reg-"+suffix
    password="isolated-runtime-fixture-passphrase"
    monkeypatch.setenv("DAEP_SELF_REGISTRATION_ENABLED","true")
    monkeypatch.setenv("DAEP_SELF_REGISTRATION_TENANT",tid)
    monkeypatch.setenv("DAEP_SELF_REGISTRATION_MODE","direct")
    monkeypatch.setenv("DAEP_SELF_REGISTRATION_CLIENT_CIDRS","10.87.45.0/24")
    monkeypatch.setenv("DAEP_SELF_REGISTRATION_TRUSTED_PROXIES","")
    with registration_db(conn) as c:
        c.execute("DELETE FROM self_registration_limits")
    body={"name":"Runtime registered","username":username,"password":password}
    async def post(payload):
        transport=httpx.ASGITransport(app=app,client=("10.87.45.22",38001))
        async with httpx.AsyncClient(transport=transport,base_url="http://isolated-test") as http:
            return await http.post("/api/v1/auth/register",json=payload)
    try:
        bad=asyncio.run(post({**body,"tenant_id":"tenant-default","role":"admin"}))
        assert bad.status_code==422 and password not in bad.text
        valid=asyncio.run(post(body))
        assert valid.status_code==201,valid.text
        assert valid.json()=={"registered":True,"username":username}
        with registration_db(conn) as c:
            row=c.execute("SELECT id,role,tenant_id,token_status FROM members WHERE username=?",(username,)).fetchone()
            member=row["id"]
            assert (row["role"],row["tenant_id"],row["token_status"])==("member",tid,"REVOKED")
            assert not c.execute("SELECT 1 FROM project_members WHERE member_id=?",(member,)).fetchone()
            assert not c.execute("SELECT 1 FROM agents WHERE owner_member_id=?",(member,)).fetchone()
            audit=c.execute("SELECT actor_member_id,tenant_id,payload FROM events WHERE event_type='member.account.self_registered' AND payload::jsonb->>'member_id'=?",(member,)).fetchone()
            assert audit["actor_member_id"] is None and audit["tenant_id"]==tid
            assert json.loads(audit["payload"])=={"member_id":member,"role":"member","creation_mode":"INTRANET_SELF_SERVICE","actor_type":"SYSTEM"}
        # The normal runtime has FORCE RLS and refuses cross-tenant reads even
        # if someone sets a different tenant id; use explicit real role session.
        with psycopg.connect(runtime_url) as c:
            c.execute("SELECT set_config('app.tenant_id','tenant-default',false)")
            assert c.execute("SELECT id FROM members WHERE id=%s",(member,)).fetchone() is None
            c.execute("SELECT set_config('app.tenant_id',%s,false)",(tid,))
            assert c.execute("SELECT id FROM members WHERE id=%s",(member,)).fetchone()[0]==member
        login=client.post("/api/v1/auth/login",json={"username":username,"password":password})
        assert login.status_code==200,login.text
        h={"Authorization":"Bearer "+login.json()["access_token"]}
        me=client.get("/api/v1/me",headers=h)
        assert me.status_code==200 and me.json()["id"]==member and me.json()["role"]=="member"
        assert client.get("/api/v1/projects",headers=h).json()==[]
        assert client.post("/api/v1/members",headers=h,json={"name":"Unauthorized"}).status_code==403
        monkeypatch.setenv("DAEP_SELF_REGISTRATION_TENANT","tenant-default")
        assert asyncio.run(post(body)).status_code==409  # global unique across tenants
        old=client.post("/api/v1/members",headers=admin,json={
            "name":"Existing admin-created account","username":"runtime-old-"+suffix,
            "password":password,"role":"member","tenant_id":"tenant-default"})
        assert old.status_code==200, old.text
        former=client.post("/api/v1/auth/login",json={"username":old.json()["username"],"password":password})
        assert former.status_code==200, former.text
        old_h={"Authorization":"Bearer "+former.json()["access_token"]}
        assert client.get("/api/v1/me",headers=old_h).status_code==200
    finally:
        with registration_db(conn) as c:
            c.execute("DELETE FROM self_registration_limits")
