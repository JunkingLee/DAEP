import hashlib
from app.main import app
from app.core.database.connection import conn
from tests.api_support import ADMIN, client


def test_web_password_login_change_password_and_logout_session_lifecycle():
    username='session.lifecycle.user'
    old_password='Initial-Password-123!'
    new_password='Changed-Password-456!'
    created=client.post('/api/v1/members',headers=ADMIN,json={
        'name':'Session Lifecycle User','username':username,'password':old_password})
    assert created.status_code==200,created.text
    member_id=created.json()['id']

    login=client.post('/api/v1/auth/login',json={'username':username,'password':old_password})
    assert login.status_code==200,login.text
    access_token=login.json()['access_token']
    headers={'Authorization':'Bearer '+access_token}
    assert client.get('/api/v1/me',headers=headers).json()['id']==member_id

    changed=client.post('/api/v1/auth/change-password',headers=headers,json={
        'current_password':old_password,'new_password':new_password})
    assert changed.status_code==200,changed.text
    rotated_token=changed.json()['access_token']
    assert rotated_token and rotated_token != access_token
    assert client.get('/api/v1/me',headers=headers).status_code==401
    rotated_headers={'Authorization':'Bearer '+rotated_token}
    assert client.get('/api/v1/me',headers=rotated_headers).status_code==200

    old_password_login=client.post('/api/v1/auth/login',json={
        'username':username,'password':old_password})
    assert old_password_login.status_code==401
    new_password_login=client.post('/api/v1/auth/login',json={
        'username':username,'password':new_password})
    assert new_password_login.status_code==200
    latest_headers={'Authorization':'Bearer '+new_password_login.json()['access_token']}

    logout=client.post('/api/v1/auth/logout',headers=latest_headers)
    assert logout.status_code==200 and logout.json()['logged_out'] is True
    assert client.get('/api/v1/me',headers=latest_headers).status_code==401


def test_tenant_creation_and_token_lifecycle():
    t=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Tenant B'}); assert t.status_code==200
    tid=t.json()['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant B Dev','tenant_id':tid}); assert m.status_code==200
    token=m.json()['token']; mid=m.json()['id']
    assert client.get('/api/v1/me',headers={'Authorization':f'Bearer {token}'}).json()['id']==mid
    revoked=client.post(f'/api/v1/members/{mid}/revoke-token',headers=ADMIN); assert revoked.status_code==200
    assert client.get('/api/v1/me',headers={'Authorization':f'Bearer {token}'}).status_code==401
    rotated=client.post(f'/api/v1/members/{mid}/rotate-token',headers=ADMIN); assert rotated.status_code==200
    new=rotated.json()['token']
    assert client.get('/api/v1/me',headers={'Authorization':f'Bearer {new}'}).status_code==200

def test_tenant_project_isolation():
    t=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Tenant C'}).json()['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant C Dev','tenant_id':t}).json()
    ch={'Authorization':f"Bearer {m['token']}"}
    p=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Tenant C Project','tenant_id':t}); assert p.status_code==200
    add=client.post(f"/api/v1/projects/{p.json()['id']}/members",headers=ADMIN,json={'member_id':m['id'],'role':'manager'}); assert add.status_code==200
    # The global admin can see all tenants; a tenant member cannot see default-tenant resources.
    default_project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Default Tenant Project'}).json()
    listed=client.get('/api/v1/projects',headers=ch).json()
    assert default_project['id'] not in [x['id'] for x in listed]
    assert p.json()['id'] in [x['id'] for x in listed]

def test_cross_tenant_membership_and_assignment_rejected():
    t=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Tenant D'}).json()['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant D Dev','tenant_id':t}).json()
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Default Only'}).json()
    add=client.post(f"/api/v1/projects/{project['id']}/members",headers=ADMIN,json={'member_id':m['id'],'role':'member'})
    assert add.status_code==400


def test_oidc_state_is_one_time_and_pkce_verifier_is_server_side():
    state, nonce, verifier = app.state.oidc["_oidc_state_record"]()
    assert len(state) > 30 and len(nonce) > 30 and len(verifier) > 40
    app.state.oidc["_verify_oidc_browser_state"](state,state)
    from fastapi import HTTPException
    try:
        app.state.oidc["_verify_oidc_browser_state"](state,'attacker-controlled-state')
        assert False, 'OIDC state must be bound to the initiating browser'
    except HTTPException as exc:
        assert exc.status_code == 400
    consumed_nonce, consumed_verifier = app.state.oidc["_consume_oidc_state"](state)
    assert consumed_nonce == nonce and consumed_verifier == verifier
    try:
        app.state.oidc["_consume_oidc_state"](state)
        assert False, 'OIDC state must not be reusable'
    except HTTPException as exc:
        assert exc.status_code == 400


def test_tenant_member_cannot_escalate_to_platform_admin():
    tenant=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Admin Boundary'}).json()['id']
    denied=client.post('/api/v1/members',headers=ADMIN,json={'name':'Fake Admin','role':'admin','tenant_id':tenant})
    assert denied.status_code==422
    tenant_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant Manager','role':'manager','tenant_id':tenant}).json()
    headers={'Authorization':f"Bearer {tenant_member['token']}"}
    assert client.get('/api/v1/tenants',headers=headers).status_code==403
    assert client.get('/api/v1/members',headers=headers).status_code==403
    assert client.post('/api/v1/tenants',headers=headers,json={'name':'forbidden'}).status_code==403


def test_rc5_secondary_admin_accounts_are_demoted_on_upgrade():
    legacy_raw='legacy-secondary-admin-token-with-32chars'
    db=conn()
    db.execute('INSERT INTO members(id,name,role,token,created_at,tenant_id,token_status) VALUES(?,?,?,?,?,?,?)',
               ('legacy-admin','Legacy secondary admin','admin',hashlib.sha256(legacy_raw.encode()).hexdigest(),'2026-01-01T00:00:00+00:00','tenant-default','ACTIVE'))
    db.commit(); db.close()
    app.state.services.init()
    headers={'Authorization':f'Bearer {legacy_raw}'}
    assert client.get('/api/v1/me',headers=headers).status_code==200
    assert client.get('/api/v1/tenants',headers=headers).status_code==403
    db=conn()
    role=db.execute("SELECT role FROM members WHERE id='legacy-admin'").fetchone()[0]
    db.close()
    assert role=='manager'


def test_oidc_callback_uses_service_context_and_restores_it(monkeypatch):
    import io
    import urllib.request
    from unittest.mock import Mock
    import jwt
    import pytest
    from fastapi import HTTPException
    from app.core.database.context import _service_ctx

    monkeypatch.setenv("DAEP_OIDC_ISSUER", "https://issuer.example")
    monkeypatch.setenv("DAEP_OIDC_CLIENT_ID", "test")
    monkeypatch.setenv("DAEP_OIDC_CLIENT_SECRET", "test")
    monkeypatch.setenv("DAEP_OIDC_REDIRECT_URI", "https://client.example/callback")
    monkeypatch.setenv("DAEP_OIDC_AUTO_PROVISION", "false")
    state, nonce, _ = app.state.oidc["_oidc_state_record"]()
    provider = Mock(side_effect=[
        io.BytesIO(b'{"token_endpoint":"https://issuer.example/token","jwks_uri":"https://issuer.example/keys"}'),
        io.BytesIO(b'{"id_token":"test"}'),
    ])
    monkeypatch.setattr(urllib.request, "urlopen", provider)
    monkeypatch.setattr(jwt, "PyJWKClient", Mock())
    monkeypatch.setattr(jwt, "decode", Mock(return_value={"nonce": nonce, "sub": state}))
    callback = next(route.endpoint for route in app.routes if route.path == "/api/v1/auth/oidc/callback")
    assert not _service_ctx.get()
    with pytest.raises(HTTPException) as error:
        callback(code="test", state=state, daep_oidc_state=state)
    assert error.value.status_code == 403
    assert error.value.detail == "OIDC identity is not provisioned"
    assert not _service_ctx.get()
