from datetime import datetime, timezone
import os, json
from app.main import app
from app.core.database.connection import conn
from app.core.time import now
from tests.api_support import ADMIN, WORKER, client, setup_project_task


def test_notification_cursor_and_idempotency():
    _,mid,token,tid=setup_project_task()
    nh={'Authorization':f'Bearer {token}'}
    for i in range(3):
        assert client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':f'M{i}','content':'x'}).status_code==200
    page1=client.get('/api/v1/me/notifications?limit=2',headers=nh).json()
    assert len(page1['items'])==2 and page1['has_more']
    page2=client.get(f"/api/v1/me/notifications?after={page1['next_cursor']}&limit=2",headers=nh).json()
    assert len(page2['items'])==1 and page2['items'][0]['seq']>page1['next_cursor']
    headers={**nh,'Idempotency-Key':'progress-once'}
    first=client.post(f'/api/v1/tasks/{tid}/progress',headers=headers,json={'progress':30}).json()
    second=client.post(f'/api/v1/tasks/{tid}/progress',headers=headers,json={'progress':30}).json()
    assert first['event_id']==second['event_id'] and second['idempotent_replay']

def test_transactional_outbox_claim_and_lease_ownership():
    _,mid,_,tid=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Dispatch','content':'hello'})
    assert sent.status_code==200
    claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-a','limit':100,'lease_seconds':30})
    assert claim.status_code==200 and claim.json()['count']>=1
    item=next(x for x in claim.json()['items'] if x['payload']['message_id']==sent.json()['id'])
    wrong=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={'worker_id':'worker-a','lease_token':'x'*40})
    assert wrong.status_code==409
    done=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={'worker_id':'worker-a','lease_token':item['lease_token']})
    assert done.status_code==200 and done.json()['status']=='SENT'
    empty=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-a','lease_token':item['lease_token']})
    assert empty.json()['count']==0

def test_outbox_failure_schedules_retry():
    _,mid,member_token,tid=setup_project_task()
    client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Retry','content':'hello'})
    claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-retry'}).json()
    item=next(x for x in claim['items'] if x['payload']['title']=='Retry')
    failed=client.post(f"/internal/v1/outbox/{item['id']}/fail",headers=WORKER,json={'worker_id':'worker-retry','lease_token':item['lease_token'],'error':'temporary broker outage'})
    assert failed.status_code==200 and failed.json()['status']=='PENDING'
    # Backoff keeps it unavailable until retry time; the inbox copy remains durable.
    assert client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-retry'}).json()['count']==0
    inbox=client.get('/api/v1/me/notifications',headers={'Authorization':f'Bearer {member_token}'})
    assert inbox.status_code==200 and len(inbox.json()['items'])==1



def test_rc26_stage9_expired_outbox_lease_reclaims_and_rejects_stale_worker():
    _,member_id,member_token,task_id=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':member_id,'task_id':task_id,
        'title':'Lease recovery','content':'Recover after worker interruption'})
    assert sent.status_code==200
    first_claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={
        'worker_id':'worker-interrupted','lease_seconds':30,'limit':100})
    assert first_claim.status_code==200
    item=next(x for x in first_claim.json()['items']
              if x['payload'].get('message_id')==sent.json()['id'])
    old_token=item['lease_token']

    # Simulate process death after claim: the lease expires without completion.
    db=conn()
    db.execute("UPDATE outbox SET lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",(item['id'],))
    db.commit();db.close()

    second_claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={
        'worker_id':'worker-recovery','lease_seconds':30,'limit':100})
    assert second_claim.status_code==200
    recovered=next(x for x in second_claim.json()['items'] if x['id']==item['id'])
    assert recovered['attempts']==item['attempts']+1
    assert recovered['lease_token']!=old_token

    stale=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={
        'worker_id':'worker-interrupted','lease_token':old_token})
    assert stale.status_code==409
    completed=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={
        'worker_id':'worker-recovery','lease_token':recovered['lease_token']})
    assert completed.status_code==200 and completed.json()['status']=='SENT'
    duplicate=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={
        'worker_id':'worker-recovery','lease_token':recovered['lease_token']})
    assert duplicate.status_code==409

    inbox=client.get('/api/v1/me/notifications',headers={'Authorization':'Bearer '+member_token})
    assert inbox.status_code==200
    assert sum(1 for x in inbox.json()['items'] if x['id']==sent.json()['id'])==1


def test_websocket_auth_uses_hashed_member_token():
    _,_,member_token,_=setup_project_task()
    with client.websocket_connect(f'/ws/v1?token={member_token}') as ws:
        greeting=ws.receive_json()
        assert greeting['type']=='connected'


def test_websocket_rejects_member_with_disabled_password_status():
    from starlette.websockets import WebSocketDisconnect
    _,member_id,member_token,_=setup_project_task()
    disabled=client.post(f'/api/v1/members/{member_id}/disable',headers=ADMIN)
    assert disabled.status_code==200, disabled.text
    # Simulate a legacy/inconsistent row where a stale token remains ACTIVE
    # after password deactivation; password_status must independently deny it.
    db=conn()
    db.execute("UPDATE members SET token_status='ACTIVE' WHERE id=?",(member_id,))
    db.commit(); db.close()
    try:
        with client.websocket_connect(f'/ws/v1?token={member_token}'):
            assert False, 'Disabled Member must not establish a notification websocket'
    except WebSocketDisconnect as exc:
        assert exc.code==1008

def test_outbox_and_audit_events_use_resource_tenant():
    tenant = client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Outbox Tenant'}).json()['id']
    member = client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant User','tenant_id':tenant}).json()
    mh={'Authorization':f"Bearer {member['token']}"}
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Tenant Project','tenant_id':tenant}).json()
    assert client.post(f"/api/v1/projects/{project['id']}/members",headers=ADMIN,json={'member_id':member['id'],'role':'manager'}).status_code==200
    req=client.post('/api/v1/requirements',headers=mh,json={'project_id':project['id'],'title':'Tenant Req'}).json()
    task=client.post('/api/v1/tasks',headers=mh,json={'requirement_id':req['id'],'title':'Tenant Task','assignee_member_ids':[member['id']]}).json()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':member['id'],'project_id':project['id'],'task_id':task['id'],'title':'Tenant dispatch','content':'hello'})
    assert sent.status_code == 200
    db=conn()
    outbox_tenant=db.execute("SELECT tenant_id FROM outbox WHERE payload::jsonb->>'message_id'=?",(sent.json()['id'],)).fetchone()[0]
    assert outbox_tenant == tenant
    db.close()
    revoke=client.post(f"/api/v1/members/{member['id']}/revoke-token",headers=ADMIN)
    assert revoke.status_code == 200
    db=conn()
    audit=db.execute("SELECT tenant_id FROM events WHERE event_type='member.token.revoked' ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    db.close()
    assert audit == tenant


def test_outbox_endpoints_reject_admin_credential_and_accept_worker_credential():
    _,mid,_,tid=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Worker auth','content':'payload'})
    assert sent.status_code==200
    denied=client.post('/internal/v1/outbox/claim',headers=ADMIN,json={'worker_id':'worker-secure'})
    assert denied.status_code==401
    accepted=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-secure'})
    assert accepted.status_code==200 and accepted.json()['count']>=1


def test_rc8_messages_have_explicit_tenant_ownership():
    with conn() as c:
        cols={r['name'] for r in c.execute('PRAGMA table_info(messages)').fetchall()}
    assert 'tenant_id' in cols

def test_rc8_git_webhook_requires_tenant_for_unscoped_events():
    old=os.environ.get('DAEP_GIT_WEBHOOK_SECRET')
    os.environ['DAEP_GIT_WEBHOOK_SECRET']='git-secret-rc8'
    try:
        missing=client.post('/api/v1/integrations/git/webhook',headers={'X-DAEP-Webhook-Secret':'git-secret-rc8'},json={'event_type':'push','commit_sha':'abc'})
        assert missing.status_code==422
        tenant=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Git Tenant'}).json()['id']
        accepted=client.post('/api/v1/integrations/git/webhook',headers={'X-DAEP-Webhook-Secret':'git-secret-rc8','X-DAEP-Tenant-ID':tenant},json={'event_type':'push','commit_sha':'abc'})
        assert accepted.status_code==200 and accepted.json()['tenant_id']==tenant
    finally:
        if old is None: os.environ.pop('DAEP_GIT_WEBHOOK_SECRET',None)
        else: os.environ['DAEP_GIT_WEBHOOK_SECRET']=old


def test_dead_letter_operator_replay_is_audited_and_admin_only():
    _,mid,_,tid=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Dead letter','content':'recover me'})
    assert sent.status_code==200
    db=conn()
    outbox_id=db.execute("SELECT id FROM outbox WHERE payload::jsonb->>'message_id'=?",(sent.json()['id'],)).fetchone()[0]
    db.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error='gateway unavailable' WHERE id=?",(outbox_id,))
    db.commit(); db.close()
    _,_,member_token,_=setup_project_task()
    member_headers={'Authorization':f'Bearer {member_token}'}
    assert client.get('/api/v1/admin/outbox/dead',headers=member_headers).status_code==403
    listing=client.get('/api/v1/admin/outbox/dead',headers=ADMIN)
    assert listing.status_code==200 and any(x['id']==outbox_id for x in listing.json()['items'])
    missing_reason=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={})
    assert missing_reason.status_code==422
    replay=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={'reason':'Broker credentials rotated'})
    assert replay.status_code==200 and replay.json()['status']=='PENDING'
    db=conn()
    row=db.execute("SELECT status,attempts,lease_token,last_error FROM outbox WHERE id=?",(outbox_id,)).fetchone()
    audit=db.execute("SELECT payload FROM events WHERE event_type='outbox.dead.replayed' ORDER BY created_at DESC LIMIT 1").fetchone()
    db.close()
    assert row==('PENDING',0,None,None)
    assert json.loads(audit[0])['reason']=='Broker credentials rotated'
    duplicate=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={'reason':'duplicate'})
    assert duplicate.status_code==409


def test_websocket_can_resume_from_client_cursor():
    _,mid,token,tid=setup_project_task()
    first=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Cursor one','content':'one'}).json()
    second=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Cursor two','content':'two'}).json()
    headers={'Authorization':f'Bearer {token}'}
    inbox=client.get('/api/v1/me/notifications',headers=headers).json()
    seqs={x['id']:x['seq'] for x in inbox['items']}
    with client.websocket_connect(f"/ws/v1?token={token}&after={seqs[first['id']]}") as ws:
        connected=ws.receive_json()
        assert connected['type']=='connected' and connected['cursor']==seqs[first['id']]
        event=ws.receive_json()
        assert event['type']=='notification' and event['message']['id']==second['id']


def test_rc26_stage15_message_outbox_integrity_reconciliation_is_read_only():
    _, member_id, _, task_id = setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':member_id,'task_id':task_id,'title':'Integrity','content':'payload'})
    assert sent.status_code==200
    db=conn()
    original=db.execute("SELECT tenant_id FROM messages WHERE id=?",(sent.json()['id'],)).fetchone()[0]
    # Inject duplicate and orphan dispatch records to exercise reconciliation findings.
    duplicate_id='obx_stage15_duplicate'
    db.execute("INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        (duplicate_id,'message.created',json.dumps({'message_id':sent.json()['id'],'recipient_member_id':member_id,'task_id':task_id}), 'PENDING',0,'2026-01-01','2026-01-01',original))
    db.execute("INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        ('obx_stage15_orphan','message.created',json.dumps({'message_id':'msg_missing','recipient_member_id':member_id,'task_id':task_id}), 'PENDING',0,'2026-01-01','2026-01-01',original))
    db.commit(); db.close()
    report=client.get('/api/v1/admin/message-delivery-integrity',headers=ADMIN)
    assert report.status_code==200
    body=report.json()
    assert body['healthy'] is False
    assert body['issue_counts']['duplicate_outbox_by_message']==1
    assert body['issue_counts']['orphaned_outbox']==1
    assert duplicate_id in body['issues']['duplicate_outbox_by_message'][sent.json()['id']]
    assert 'obx_stage15_orphan' in body['issues']['orphaned_outbox']
    # The diagnostic endpoint must not mutate either source table.
    db=conn()
    assert db.execute("SELECT COUNT(*) FROM outbox WHERE id IN (?,?)",(duplicate_id,'obx_stage15_orphan')).fetchone()[0]==2
    db.close()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Integrity outsider'}).json()
    denied=client.get('/api/v1/admin/message-delivery-integrity',headers={'Authorization':f"Bearer {outsider['token']}"})
    assert denied.status_code==403



def test_rc26_stage16_admin_restores_only_missing_message_outbox_once():
    pid,member_id,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage16 Recovery Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
        'message_type':'COLLABORATION','title':'Stage16 recovery','content':'recover payload'})
    assert sent.status_code==200,sent.text
    mid=sent.json()['id']
    with conn() as db:
        db.execute("DELETE FROM outbox WHERE event_type='message.created' AND payload::jsonb->>'message_id'=?",(mid,))
    denied_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage16 Non Admin'}).json()
    denied=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',
        headers={'Authorization':f"Bearer {denied_member['token']}"},json={'reason':'unauthorized'})
    assert denied.status_code==403
    missing_reason=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,json={})
    assert missing_reason.status_code==422
    restored=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,
                         json={'reason':'Operator confirmed missing dispatch record'})
    assert restored.status_code==200,restored.text
    body=restored.json()
    assert body['restored'] is True and body['status']=='PENDING'
    repeated=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,
                         json={'reason':'Retry should be refused'})
    assert repeated.status_code==409
    with conn() as db:
        rows=db.execute("SELECT id,status,payload,tenant_id FROM outbox WHERE event_type='message.created' AND payload::jsonb->>'message_id'=?",(mid,)).fetchall()
        assert len(rows)==1
        assert rows[0][0]==body['outbox_id'] and rows[0][1]=='PENDING'
        payload=json.loads(rows[0][2])
        assert payload['recipient_member_id']==recipient['id']
        assert payload['project_id']==pid and payload['task_id']==task_id
        assert rows[0][3]
        audits=db.execute("SELECT event_type,payload,task_id FROM events WHERE event_type='message.outbox.restored'").fetchall()
        matches=[x for x in audits if json.loads(x[1]).get('message_id')==mid]
        assert len(matches)==1 and matches[0][2]==task_id



def test_rc26_stage17_message_delivery_overview_separates_dispatch_and_ack():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage17 Delivery Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    mids=[]
    for label in ('pending','sent','dead'):
        response=client.post('/api/v1/messages',headers=ADMIN,json={
            'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
            'message_type':'COLLABORATION','title':label,'content':'private body'})
        assert response.status_code==200,response.text
        mids.append(response.json()['id'])
    with conn() as db:
        for mid,status in zip(mids,('PENDING','SENT','DEAD')):
            db.execute("UPDATE outbox SET status=?,attempts=CASE WHEN ?='DEAD' THEN 8 ELSE attempts END,last_error=CASE WHEN ?='DEAD' THEN 'broker unavailable' ELSE NULL END,sent_at=CASE WHEN ?='SENT' THEN '2026-11-19T00:00:00+00:00' ELSE NULL END WHERE event_type='message.created' AND payload::jsonb->>'message_id'=?",
                       (status,status,status,status,mid))
    ack=client.post(f'/api/v1/messages/{mids[1]}/ack',
        headers={'Authorization':f"Bearer {recipient['token']}"},json={'status':'ACKNOWLEDGED'})
    assert ack.status_code==200,ack.text
    overview=client.get('/api/v1/admin/message-delivery',headers=ADMIN)
    assert overview.status_code==200,overview.text
    data=overview.json()
    rows={item['message_id']:item for item in data['items'] if item['message_id'] in mids}
    assert rows[mids[0]]['dispatch_status']=='PENDING'
    assert rows[mids[0]]['ack_status']=='PENDING'
    assert rows[mids[1]]['dispatch_status']=='SENT'
    assert rows[mids[1]]['ack_status']=='ACKNOWLEDGED'
    assert rows[mids[2]]['dispatch_status']=='DEAD'
    assert rows[mids[2]]['ack_status']=='PENDING'
    assert rows[mids[2]]['dispatch_records'][0]['last_error']=='broker unavailable'
    assert 'content' not in rows[mids[0]] and 'title' not in rows[mids[0]]
    filtered=client.get('/api/v1/admin/message-delivery?dispatch_status=DEAD',headers=ADMIN)
    assert filtered.status_code==200
    assert all(x['dispatch_status']=='DEAD' for x in filtered.json()['items'])
    invalid=client.get('/api/v1/admin/message-delivery?ack_status=DELIVERED',headers=ADMIN)
    assert invalid.status_code==422
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage17 outsider'}).json()
    denied=client.get('/api/v1/admin/message-delivery',
        headers={'Authorization':f"Bearer {outsider['token']}"})
    assert denied.status_code==403



def test_rc26_stage18_project_message_delivery_sla_and_incident_review():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage18 SLA Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    mids=[]
    for label in ('dead','ack-overdue','healthy'):
        response=client.post('/api/v1/messages',headers=ADMIN,json={
            'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
            'message_type':'COLLABORATION','title':label,'content':'not exposed'})
        assert response.status_code==200,response.text
        mids.append(response.json()['id'])
    with conn() as db:
        db.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error='broker failed' WHERE event_type='message.created' AND payload::jsonb->>'message_id'=?",(mids[0],))
        db.execute("UPDATE outbox SET status='SENT',sent_at='2020-01-01T00:00:00+00:00' WHERE event_type='message.created' AND payload::jsonb->>'message_id'=?",(mids[1],))
        db.execute("UPDATE outbox SET status='SENT',sent_at=? WHERE event_type='message.created' AND payload::jsonb->>'message_id'=?",(datetime.now(timezone.utc).isoformat(),mids[2]))
        db.execute("UPDATE messages SET status='ACKNOWLEDGED',acked_at=? WHERE id=?",(datetime.now(timezone.utc).isoformat(),mids[2]))
    health=client.get(f'/api/v1/projects/{pid}/message-delivery-health?dispatch_sla_seconds=10&ack_sla_seconds=10',headers=ADMIN)
    assert health.status_code==200,health.text
    report=health.json()
    categories={x['message_id']:x['category'] for x in report['incidents']}
    assert categories[mids[0]]=='DISPATCH_DEAD'
    assert categories[mids[1]]=='ACK_OVERDUE'
    assert mids[2] not in categories
    assert report['ack_counts']['ACKNOWLEDGED']>=1
    assert 'content' not in str(report)
    member_header={'Authorization':f"Bearer {recipient['token']}"}
    visible=client.get(f'/api/v1/projects/{pid}/message-delivery-health',headers=member_header)
    assert visible.status_code==200
    other=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Stage18 other project'}).json()
    denied=client.get(f"/api/v1/projects/{other['id']}/message-delivery-health",headers=member_header)
    assert denied.status_code==403
    bad=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mids[0]}/review',
        headers=member_header,json={'disposition':'RESOLVED','comment':'checked'})
    assert bad.status_code==403
    reviewed=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mids[0]}/review',
        headers=ADMIN,json={'disposition':'INVESTIGATING','comment':'Investigating broker failure'})
    assert reviewed.status_code==200,reviewed.text
    with conn() as db:
        events=db.execute("SELECT event_type,payload FROM events WHERE event_type='message.delivery.incident.reviewed'").fetchall()
    assert any(json.loads(payload).get('message_id')==mids[0] for _,payload in events)



def test_collaboration_grant_notifications_read_state_and_worker_reminders():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Notification Lifecycle Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    pending = client.get("/api/v1/me/notifications", headers=owner_headers,
                         params={"status": "PENDING"})
    assert pending.status_code == 200, pending.text
    created_notice = [x for x in pending.json()["items"]
                      if x["message_type"] == "AGENT_COLLABORATION_GRANT"
                      and x["title"] == "Agent 协作授权已创建"]
    assert len(created_notice) == 1
    assert pending.json()["unread_count"] >= 1

    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    all_items = client.get("/api/v1/me/notifications", headers=owner_headers,
                           params={"status": "ALL"})
    assert all_items.status_code == 200, all_items.text
    accepted_notice = [x for x in all_items.json()["items"]
                       if x["title"] == "Agent 已接受协作授权"]
    assert len(accepted_notice) == 1

    notice_id = accepted_notice[0]["id"]
    acked = client.post(f"/api/v1/messages/{notice_id}/ack", headers=owner_headers,
                        json={"status": "ACKNOWLEDGED"})
    assert acked.status_code == 200, acked.text
    read_items = client.get("/api/v1/me/notifications", headers=owner_headers,
                            params={"status": "ACKNOWLEDGED"})
    assert read_items.status_code == 200, read_items.text
    assert any(x["id"] == notice_id for x in read_items.json()["items"])
    assert not any(x["id"] == notice_id for x in client.get(
        "/api/v1/me/notifications", headers=owner_headers,
        params={"status": "PENDING"}).json()["items"])

    with conn() as c:
        reminder_expiry = (datetime.now(timezone.utc) + __import__("datetime").timedelta(days=2)).isoformat()
        c.execute("UPDATE agent_collaboration_grants SET expires_at=? WHERE id=?",
                  (reminder_expiry, grant_id))
    denied = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                         headers=owner_headers, json={})
    assert denied.status_code == 401, denied.text
    first = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                        headers=WORKER, json={})
    assert first.status_code == 200, first.text
    assert first.json()["reminders_dispatched"] == 1
    assert first.json()["dispatched"] >= 1
    second = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                         headers=WORKER, json={})
    assert second.status_code == 200, second.text
    assert second.json()["dispatched"] == 0
    reminders = client.get("/api/v1/me/notifications", headers=owner_headers,
                           params={"status": "PENDING"})
    reminder_items = [x for x in reminders.json()["items"]
                      if x["message_type"] == "AGENT_COLLABORATION_GRANT_REMINDER"]
    assert len(reminder_items) == 1
    assert "不会自动续期" in reminder_items[0]["content"]
    with conn() as c:
        reminder_events = c.execute(
            "SELECT COUNT(*) n FROM events WHERE event_type='agent.collaboration_grant.reminder_sent' AND task_id=?",
            (task_id,)).fetchone()["n"]
        outbox_count = c.execute(
            "SELECT COUNT(*) n FROM outbox WHERE event_type='message.created' AND payload LIKE ?",
            ('%AGENT_COLLABORATION_GRANT_REMINDER%',)).fetchone()["n"]
    assert reminder_events == 1
    assert outbox_count >= 1

    # The same worker cycle also materializes already-expired Grants and notifies their Owner.
    second_agent = client.post("/api/v1/agents", headers=owner_headers,
                               json={"name": "Expired Grant Notification Agent"})
    assert second_agent.status_code == 200, second_agent.text
    second_id = second_agent.json()["agent"]["id"]
    second_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": second_id, "scopes": ["session.read"],
        "expires_in_days": 10})
    assert second_grant.status_code == 200, second_grant.text
    expired_id = second_grant.json()["id"]
    expired_created = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=3)).isoformat()
    expired_at = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=1)).isoformat()
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (expired_created, expired_at, expired_id))
    swept = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                        headers=WORKER, json={})
    assert swept.status_code == 200, swept.text
    assert swept.json()["expired_dispatched"] >= 1
    with conn() as c:
        expired_status = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                                   (expired_id,)).fetchone()["status"]
    assert expired_status == "EXPIRED"
    expired_notices = client.get("/api/v1/me/notifications", headers=owner_headers,
                                 params={"status": "PENDING"})
    assert any(x["title"] == "Agent 协作授权已过期"
               and "Expired Grant Notification Agent" in x["content"] for x in expired_notices.json()["items"])

    invalid_filter = client.get("/api/v1/me/notifications", headers=owner_headers,
                                params={"status": "UNREAD"})
    assert invalid_filter.status_code == 422



def test_disabling_expiry_reminders_does_not_disable_grant_expiration():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Reminder Preference Boundary Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    preferences = client.put("/api/v1/me/notification-preferences",
        headers=owner_headers, json={
            "collaboration_grant_events": True,
            "collaboration_expiry_reminders": False,
            "reminder_days": [7, 3, 1],
        })
    assert preferences.status_code == 200, preferences.text

    # Reminder suppression must not affect the authorization lifecycle.
    soon = (datetime.now(timezone.utc) + __import__("datetime").timedelta(days=2)).isoformat()
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET expires_at=? WHERE id=?",
                  (soon, grant_id))
    reminder_run = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                               headers=WORKER, json={})
    assert reminder_run.status_code == 200, reminder_run.text
    assert reminder_run.json()["reminders_dispatched"] == 0
    with conn() as c:
        state = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                          (grant_id,)).fetchone()["status"]
    assert state in ("AUTHORIZED", "ACCEPTED")

    # Even with reminders disabled, an actually expired grant is still expired.
    past = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=1)).isoformat()
    created_before_expiry = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=3)).isoformat()
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (created_before_expiry, past, grant_id))
    expiry_run = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                             headers=WORKER, json={})
    assert expiry_run.status_code == 200, expiry_run.text
    assert expiry_run.json()["expired_dispatched"] == 1
    with conn() as c:
        state = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                          (grant_id,)).fetchone()["status"]
    assert state == "EXPIRED"

    # The preference suppresses reminders, not expiry lifecycle notices.
    notices = client.get("/api/v1/me/notifications", headers=owner_headers,
                         params={"status": "ALL"})
    assert notices.status_code == 200, notices.text
    assert not any(x["message_type"] == "AGENT_COLLABORATION_GRANT_REMINDER"
                   for x in notices.json()["items"])
    assert any(x["title"] == "Agent 协作授权已过期"
               for x in notices.json()["items"])



def test_member_notification_delivery_view_correlates_outbox_and_inbox_ack():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {'Authorization': f'Bearer {owner_token}'}
    with conn() as c:
        message_id = app.state.services.enqueue_member_notification(
            c, owner_id, 'tenant-default', task_id, pid,
            'AGENT_COLLABORATION_GRANT', 'Delivery observability test',
            'A notification used to verify outbox and inbox correlation.',
            'NORMAL', 'test-notification-delivery-observability:' + task_id)
    assert message_id

    pending = client.get('/api/v1/me/notification-delivery',
                         headers=owner_headers, params={'status':'PENDING'})
    assert pending.status_code == 200, pending.text
    item = next(x for x in pending.json()['items'] if x['id'] == message_id)
    assert item['delivery_status'] == 'PENDING'
    assert item['delivery']['event_type'] == 'message.created'
    assert item['delivery']['attempts'] == 0

    # A terminal broker failure remains visible to the owning Member without
    # exposing operator-only replay controls or lease credentials.
    with conn() as c:
        c.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error=? "
                  "WHERE event_type='message.created' AND payload LIKE ?",
                  ('broker permanently unavailable', '%' + message_id + '%'))
    dead = client.get('/api/v1/me/notification-delivery',
                      headers=owner_headers, params={'status':'PENDING'})
    assert dead.status_code == 200, dead.text
    dead_item = next(x for x in dead.json()['items'] if x['id'] == message_id)
    assert dead_item['delivery_status'] == 'DEAD'
    assert dead_item['delivery']['attempts'] == 8
    assert dead_item['delivery']['last_error'] == 'broker permanently unavailable'
    assert 'lease_owner' not in dead_item['delivery']
    assert 'lease_token' not in dead_item['delivery']

    with conn() as c:
        c.execute("UPDATE outbox SET status='SENT',sent_at=?,last_error=NULL WHERE id IN "
                  "(SELECT id FROM outbox WHERE payload LIKE ?)",
                  (now(), '%' + message_id + '%'))
    ack = client.post(f'/api/v1/messages/{message_id}/ack',
                      headers=owner_headers, json={'status':'ACKNOWLEDGED'})
    assert ack.status_code == 200, ack.text

    acknowledged = client.get('/api/v1/me/notification-delivery',
                              headers=owner_headers, params={'status':'ACKNOWLEDGED'})
    assert acknowledged.status_code == 200, acknowledged.text
    item = next(x for x in acknowledged.json()['items'] if x['id'] == message_id)
    assert item['status'] == 'ACKNOWLEDGED'
    assert item['delivery_status'] == 'SENT'
    assert item['acked_at']
    assert item['delivery']['sent_at']

    audit = client.get('/api/v1/me/notification-audit',
                       headers=owner_headers, params={'task_id':task_id})
    assert audit.status_code == 200, audit.text
    assert any(x['event_type'] == 'notification.queued'
               and x['payload'].get('message_id') == message_id
               for x in audit.json()['items'])

    agent_denied = client.get('/api/v1/me/notification-delivery',
                              headers={'Authorization':'Bearer invalid-agent-token'})
    assert agent_denied.status_code == 401


def test_member_notification_preferences_defaults_validation_and_scope():
    project_id, owner_id, owner_token, task_id = setup_project_task()
    headers = {'Authorization': f'Bearer {owner_token}'}

    defaults = client.get('/api/v1/me/notification-preferences', headers=headers)
    assert defaults.status_code == 200, defaults.text
    assert defaults.json()['member_id'] == owner_id
    assert defaults.json()['collaboration_grant_events'] is True
    assert defaults.json()['collaboration_expiry_reminders'] is True
    assert defaults.json()['reminder_days'] == [7, 3, 1]

    updated = client.put('/api/v1/me/notification-preferences', headers=headers, json={
        'collaboration_grant_events': False,
        'collaboration_expiry_reminders': True,
        'reminder_days': [3, 1],
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()['collaboration_grant_events'] is False
    assert updated.json()['collaboration_expiry_reminders'] is True
    assert updated.json()['reminder_days'] == [3, 1]

    invalid = client.put('/api/v1/me/notification-preferences', headers=headers, json={
        'collaboration_grant_events': 'false',
        'collaboration_expiry_reminders': True,
        'reminder_days': [2],
    })
    assert invalid.status_code == 422, invalid.text

    persisted = client.get('/api/v1/me/notification-preferences', headers=headers)
    assert persisted.json()['reminder_days'] == [3, 1]
    assert persisted.json()['collaboration_grant_events'] is False

    # Disabling grant-event notifications suppresses only the notification;
    # it does not alter the underlying collaboration grant lifecycle.
    with conn() as c:
        suppressed = app.state.services.enqueue_member_notification(
            c, owner_id, 'tenant-default', task_id, project_id,
            'AGENT_COLLABORATION_GRANT', 'Suppressed preference test',
            'This message must not enter the inbox or outbox.',
            'NORMAL', 'preference-disabled:' + task_id)
    assert suppressed is None

    denied = client.get('/api/v1/me/notification-preferences',
                        headers={'Authorization': 'Bearer invalid-agent-token'})
    assert denied.status_code == 401, denied.text
