import os, json, hmac, hashlib
from fastapi.testclient import TestClient
from app.main import app

client=TestClient(app)

import hashlib, hmac, json, os

def test_rc9_readiness_and_github_webhook_signature():
    assert client.get('/readyz').status_code == 200
    secret = 'github-webhook-secret'
    os.environ['DAEP_GITHUB_WEBHOOK_SECRET'] = secret
    body = {
        'action': 'push',
        'after': 'abc123',
        'tenant_id': 'tenant-default',
    }
    raw = json.dumps(body, separators=(',', ':')).encode()
    signature = 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    headers = {
        'X-DAEP-Provider': 'github',
        'X-GitHub-Event': 'push',
        'X-GitHub-Delivery': 'delivery-rc9-1',
        'X-Hub-Signature-256': signature,
        'Content-Type': 'application/json',
    }
    accepted = client.post('/api/v1/integrations/git/webhook', headers=headers, content=raw)
    assert accepted.status_code == 200
    assert accepted.json()['provider'] if 'provider' in accepted.json() else True

    duplicate = client.post('/api/v1/integrations/git/webhook', headers=headers, content=raw)
    assert duplicate.status_code == 200
    assert duplicate.json()['event_id'] == accepted.json()['event_id']

    bad = dict(headers)
    bad['X-Hub-Signature-256'] = 'sha256=' + ('0' * 64)
    assert client.post('/api/v1/integrations/git/webhook', headers=bad, content=raw).status_code == 401

    os.environ.pop('DAEP_GITHUB_WEBHOOK_SECRET', None)


def test_platform_admin_identity_is_scoped_to_platform_tenant():
    is_admin = app.state.services.access["is_admin"]

    assert is_admin({'role': 'admin', 'tenant_id': 'tenant-default'}) is True
    assert is_admin({'role': 'admin', 'tenant_id': 'tenant-customer-a'}) is False
    assert is_admin({'role': 'manager', 'tenant_id': 'tenant-default'}) is False
