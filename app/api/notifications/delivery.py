"""Notification inbox, message delivery and transactional outbox API routes."""

import json
import secrets
import uuid
from datetime import datetime, timezone

from fastapi import Header, HTTPException


def register_notification_delivery_routes(
    app,
    conn,
    actor,
    now,
    AckIn,
    require_task_access,
    require_worker,
    DATABASE_URL,
    is_admin,
    begin_serialized_write,
    require_project_access,
    event,
):
    @app.get('/api/v1/me/notifications')
    def notifications(authorization:str=Header(None),after:int=0,limit:int=50,status:str='PENDING'):
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER': raise HTTPException(403,'Member authentication required')
        limit=max(1,min(limit,100)); status=status.upper()
        if status not in ('PENDING','ACKNOWLEDGED','REJECTED','ALL'):
            raise HTTPException(422,'status must be PENDING, ACKNOWLEDGED, REJECTED or ALL')
        with conn() as c:
            if status=='ALL':
                rows=[dict(x) for x in c.execute('SELECT * FROM messages WHERE recipient_member_id=? AND seq>? ORDER BY seq LIMIT ?', (a['id'],after,limit))]
            else:
                rows=[dict(x) for x in c.execute('SELECT * FROM messages WHERE recipient_member_id=? AND status=? AND seq>? ORDER BY seq LIMIT ?', (a['id'],status,after,limit))]
            for row in rows:
                if row['status']=='PENDING': c.execute('UPDATE messages SET attempts=attempts+1,last_attempt_at=? WHERE id=?',(now(),row['id']))
            unread=c.execute("SELECT COUNT(*) n FROM messages WHERE recipient_member_id=? AND status='PENDING'",(a['id'],)).fetchone()['n']
            return {'items':rows,'next_cursor':rows[-1]['seq'] if rows else after,'has_more':len(rows)==limit,
                    'unread_count':unread,'status':status}
    @app.post('/api/v1/messages/{mid}/ack')
    def ack(mid:str,b:AckIn,authorization: str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER': raise HTTPException(403,'Member authentication required')
        if b.status not in ('ACKNOWLEDGED','REJECTED'): raise HTTPException(422,'Invalid acknowledgement status')
        with conn() as c:
            existing=c.execute('SELECT status,task_id,tenant_id FROM messages WHERE id=? AND recipient_member_id=?',(mid,a['id'])).fetchone()
            if not existing: raise HTTPException(404,'Message not found for current member')
            if existing['status'] in ('ACKNOWLEDGED','REJECTED'):
                if existing['status'] != b.status: raise HTTPException(409,'Message has already reached a different terminal status')
                return {'id':mid,'status':existing['status'],'idempotent':True}
            stamp=now()
            cur=c.execute("UPDATE messages SET status=?,acked_at=? WHERE id=? AND recipient_member_id=? AND status='PENDING'",(b.status,stamp,mid,a['id']))
            if cur.rowcount==0: raise HTTPException(409,'Message status changed; retry the request')
            event(c,'message.acknowledged',a['id'],existing['task_id'],{'message_id':mid,'status':b.status},tenant_override=existing['tenant_id'])
        return {'id':mid,'status':b.status,'idempotent':False}
    @app.get('/api/v1/tasks/{tid}/events')
    def task_events(tid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_task_access(c,tid,a)
            return [dict(x) for x in c.execute('SELECT * FROM events WHERE task_id=? ORDER BY created_at',(tid,))]
    @app.post('/internal/v1/outbox/claim')
    def claim_outbox(body:dict,authorization:str=Header(None)):
        require_worker(authorization)
        worker=str(body.get('worker_id','')).strip()
        if not worker or len(worker)>120: raise HTTPException(422,'worker_id is required (max 120 chars)')
        limit=max(1,min(int(body.get('limit',20)),100)); lease_seconds=max(10,min(int(body.get('lease_seconds',60)),900))
        claimed=[]; timestamp=datetime.now(timezone.utc); stamp=timestamp.isoformat()
        with conn() as c:
            is_pg=DATABASE_URL.startswith(('postgresql://','postgres://'))
            if not is_pg: c.execute('BEGIN IMMEDIATE')
            query="SELECT * FROM outbox WHERE (status='PENDING' AND available_at<=?) OR (status='IN_FLIGHT' AND lease_until<=?) ORDER BY created_at LIMIT ?"
            if is_pg: query += " FOR UPDATE SKIP LOCKED"
            rows=c.execute(query,(stamp,stamp,limit)).fetchall()
            for row in rows:
                lease_until=datetime.fromtimestamp(timestamp.timestamp()+lease_seconds,timezone.utc).isoformat()
                lease_token=secrets.token_urlsafe(32)
                cur=c.execute("UPDATE outbox SET status='IN_FLIGHT',attempts=attempts+1,lease_until=?,lease_owner=?,lease_token=? WHERE id=? AND ((status='PENDING' AND available_at<=?) OR (status='IN_FLIGHT' AND lease_until<=?))",(lease_until,worker,lease_token,row['id'],stamp,stamp))
                if cur.rowcount:
                    item=dict(row); item.update(status='IN_FLIGHT',attempts=row['attempts']+1,lease_until=lease_until,lease_owner=worker,lease_token=lease_token,payload=json.loads(row['payload']))
                    claimed.append(item)
        return {'items':claimed,'count':len(claimed)}
    
    @app.post('/internal/v1/outbox/{outbox_id}/complete')
    def complete_outbox(outbox_id:str,body:dict,authorization:str=Header(None)):
        require_worker(authorization)
        worker=str(body.get('worker_id','')).strip(); lease_token=str(body.get('lease_token',''))
        if not worker or len(worker)>120 or len(lease_token)<32: raise HTTPException(422,'worker_id and lease_token are required')
        with conn() as c:
            stamp=now()
            cur=c.execute("UPDATE outbox SET status='SENT',sent_at=?,lease_until=NULL,lease_owner=NULL,lease_token=NULL,last_error=NULL WHERE id=? AND status='IN_FLIGHT' AND lease_owner=? AND lease_token=? AND lease_until>?",(stamp,outbox_id,worker,lease_token,stamp))
            if not cur.rowcount: raise HTTPException(409,'Outbox lease not owned by worker or item is not in flight')
        return {'id':outbox_id,'status':'SENT'}
    
    @app.post('/internal/v1/outbox/{outbox_id}/fail')
    def fail_outbox(outbox_id:str,body:dict,authorization:str=Header(None)):
        require_worker(authorization)
        worker=str(body.get('worker_id','')).strip(); lease_token=str(body.get('lease_token','')); error=str(body.get('error','Delivery failed'))[:2000]
        if not worker or len(worker)>120 or len(lease_token)<32: raise HTTPException(422,'worker_id and lease_token are required')
        with conn() as c:
            stamp=now()
            row=c.execute("SELECT attempts FROM outbox WHERE id=? AND status='IN_FLIGHT' AND lease_owner=? AND lease_token=? AND lease_until>?",(outbox_id,worker,lease_token,stamp)).fetchone()
            if not row: raise HTTPException(409,'Outbox lease not owned, expired, or item is not in flight')
            attempts=row['attempts']; terminal=attempts>=8
            delay=min(3600,5*(2**min(attempts-1,10)))
            available=datetime.fromtimestamp(datetime.now(timezone.utc).timestamp()+delay,timezone.utc).isoformat()
            cur=c.execute("UPDATE outbox SET status=?,available_at=?,lease_until=NULL,lease_owner=NULL,lease_token=NULL,last_error=? WHERE id=? AND status='IN_FLIGHT' AND lease_owner=? AND lease_token=? AND lease_until>?",('DEAD' if terminal else 'PENDING',available,error,outbox_id,worker,lease_token,stamp))
            if not cur.rowcount: raise HTTPException(409,'Outbox lease changed or expired during failure acknowledgement')
        return {'id':outbox_id,'status':'DEAD' if terminal else 'PENDING','retry_after_seconds':None if terminal else delay}
    
    @app.get('/api/v1/admin/outbox/dead')
    def list_dead_outbox(limit:int=50,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        limit=max(1,min(limit,200))
        with conn() as c:
            rows=c.execute("SELECT id,event_type,status,attempts,available_at,last_error,created_at,tenant_id FROM outbox WHERE status='DEAD' ORDER BY created_at LIMIT ?",(limit,)).fetchall()
            return {'items':[dict(x) for x in rows],'count':len(rows)}
    
    @app.post('/api/v1/admin/messages/{message_id}/restore-outbox')
    def restore_missing_message_outbox(message_id:str,body:dict,authorization:str=Header(None)):
        """Explicitly restore one missing message dispatch record; never duplicates an existing dispatch."""
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        reason=str(body.get('reason','')).strip()
        if not reason or len(reason)>1000: raise HTTPException(422,'A recovery reason (1-1000 characters) is required')
        with conn() as c:
            begin_serialized_write(c)
            query='SELECT * FROM messages WHERE id=?'
            query += ' FOR UPDATE'
            message=c.execute(query,(message_id,)).fetchone()
            if not message: raise HTTPException(404,'Message not found')
            existing_rows=c.execute("SELECT id,payload FROM outbox WHERE event_type='message.created'").fetchall()
            matching=[]
            for item in existing_rows:
                try:
                    if json.loads(item['payload']).get('message_id')==message_id: matching.append(item['id'])
                except (TypeError,ValueError):
                    continue
            if matching:
                raise HTTPException(409,'A message.created outbox record already exists; refusing duplicate recovery')
            project_id=None
            if message['task_id']:
                project=c.execute('SELECT r.project_id FROM tasks t JOIN requirements r ON r.id=t.requirement_id WHERE t.id=?',(message['task_id'],)).fetchone()
                if project: project_id=project['project_id']
            payload={'message_id':message_id,'recipient_member_id':message['recipient_member_id'],
                     'project_id':project_id,'task_id':message['task_id'],'message_type':message['message_type'],
                     'title':message['title'],'content':message['content'],'priority':message['priority']}
            stamp=now(); outbox_id='obx_'+uuid.uuid4().hex
            c.execute('INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',
                      (outbox_id,'message.created',json.dumps(payload),'PENDING',0,stamp,stamp,message['tenant_id']))
            event(c,'message.outbox.restored',a['id'],message['task_id'],
                  {'message_id':message_id,'outbox_id':outbox_id,'reason':reason},tenant_override=message['tenant_id'])
        return {'message_id':message_id,'outbox_id':outbox_id,'status':'PENDING','restored':True}
    
    @app.get('/api/v1/projects/{project_id}/message-delivery-health')
    def project_message_delivery_health(project_id:str,authorization:str=Header(None),
                                        dispatch_sla_seconds:int=120,ack_sla_seconds:int=300,
                                        limit:int=100):
        """Project-scoped delivery SLA health; broker dispatch and recipient ACK clocks are separate."""
        a=actor(authorization)
        dispatch_sla_seconds=max(10,min(dispatch_sla_seconds,86400))
        ack_sla_seconds=max(10,min(ack_sla_seconds,604800))
        limit=max(1,min(limit,500))
        stamp=datetime.now(timezone.utc)
        incidents=[]
        with conn() as c:
            require_project_access(c,project_id,a)
            messages=c.execute("""SELECT m.id,m.recipient_member_id,m.tenant_id,m.task_id,m.status,m.created_at,m.acked_at
                FROM messages m JOIN tasks t ON t.id=m.task_id
                JOIN requirements r ON r.id=t.requirement_id
                WHERE r.project_id=? ORDER BY m.seq DESC LIMIT ?""",(project_id,limit)).fetchall()
            outbox=c.execute("SELECT id,payload,status,attempts,available_at,lease_until,lease_owner,last_error,created_at,sent_at FROM outbox WHERE event_type='message.created'").fetchall()
        by_message={}
        malformed=0
        for row in outbox:
            try:
                mid=json.loads(row['payload']).get('message_id')
                if isinstance(mid,str) and mid: by_message.setdefault(mid,[]).append(row)
                else: malformed+=1
            except (TypeError,ValueError):
                malformed+=1
        dispatch_counts={k:0 for k in ('HEALTHY','MISSING','DUPLICATE','DEAD','DISPATCH_OVERDUE')}
        ack_counts={k:0 for k in ('NOT_DUE','ACK_OVERDUE','ACKNOWLEDGED','REJECTED')}
        def parse_stamp(value):
            if not value: return None
            try:
                parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except (TypeError,ValueError):
                return None
        for message in messages:
            records=by_message.get(message['id'],[])
            dispatch='HEALTHY'; ack='NOT_DUE'; detail=None
            if not records:
                dispatch='MISSING'; detail='No message.created outbox record'
            elif len(records)>1:
                dispatch='DUPLICATE'; detail='Multiple message.created outbox records'
            elif records[0]['status']=='DEAD':
                dispatch='DEAD'; detail=records[0]['last_error'] or 'Outbox entered DEAD state'
            elif records[0]['status'] in ('PENDING','IN_FLIGHT'):
                created=parse_stamp(records[0]['created_at'])
                if created and (stamp-created).total_seconds()>dispatch_sla_seconds:
                    dispatch='DISPATCH_OVERDUE'; detail='Broker dispatch exceeded SLA'
            elif records[0]['status']!='SENT':
                dispatch='HEALTHY'; detail='Unrecognized outbox state: '+str(records[0]['status'])
            if dispatch in dispatch_counts: dispatch_counts[dispatch]+=1
            if message['status'] in ('ACKNOWLEDGED','REJECTED'):
                ack=message['status']
            elif records and len(records)==1 and records[0]['status']=='SENT':
                sent=parse_stamp(records[0]['sent_at'])
                if sent and (stamp-sent).total_seconds()>ack_sla_seconds:
                    ack='ACK_OVERDUE'
            if ack in ack_counts: ack_counts[ack]+=1
            if dispatch!='HEALTHY':
                incidents.append({'message_id':message['id'],'task_id':message['task_id'],
                    'category':'DISPATCH_'+dispatch,'dispatch_status':dispatch,'ack_status':ack,
                    'age_seconds':max(0,int((stamp-(parse_stamp(message['created_at']) or stamp)).total_seconds())),
                    'detail':detail})
            if ack=='ACK_OVERDUE':
                incidents.append({'message_id':message['id'],'task_id':message['task_id'],
                    'category':'ACK_OVERDUE','dispatch_status':dispatch,'ack_status':ack,
                    'age_seconds':max(0,int((stamp-(parse_stamp(records[0]['sent_at']) or stamp)).total_seconds())),
                    'detail':'Broker dispatch completed but recipient ACK exceeded SLA'})
        return {'project_id':project_id,'generated_at':stamp.isoformat(),
            'policy':{'dispatch_sla_seconds':dispatch_sla_seconds,'ack_sla_seconds':ack_sla_seconds},
            'checked_messages':len(messages),'truncated':len(messages)==limit,
            'dispatch_counts':dispatch_counts,'ack_counts':ack_counts,
            'incident_count':len(incidents),'incidents':incidents[:limit],
            'malformed_outbox_records_seen':malformed,
            'semantics':'ACK SLA starts at outbox sent_at only. SENT is broker dispatch completion, not recipient ACK.'}
    
    @app.post('/api/v1/projects/{project_id}/message-delivery-incidents/{message_id}/review')
    def review_message_delivery_incident(project_id:str,message_id:str,body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        disposition=str(body.get('disposition','')).strip().upper()
        comment=str(body.get('comment','')).strip()
        if disposition not in ('INVESTIGATING','RESOLVED','ACCEPTED_RISK'):
            raise HTTPException(422,'disposition must be INVESTIGATING, RESOLVED, or ACCEPTED_RISK')
        if not comment or len(comment)>2000:
            raise HTTPException(422,'A review comment (1-2000 characters) is required')
        with conn() as c:
            require_project_access(c,project_id,a,write=True)
            row=c.execute("""SELECT m.task_id,m.tenant_id FROM messages m JOIN tasks t ON t.id=m.task_id
                JOIN requirements r ON r.id=t.requirement_id WHERE m.id=? AND r.project_id=?""",
                (message_id,project_id)).fetchone()
            if not row: raise HTTPException(404,'Project message not found')
            event(c,'message.delivery.incident.reviewed',a['id'],row['task_id'],
                  {'project_id':project_id,'message_id':message_id,'disposition':disposition,'comment':comment},
                  tenant_override=row['tenant_id'])
        return {'project_id':project_id,'message_id':message_id,'disposition':disposition,'recorded':True}
    
    
    @app.get('/api/v1/admin/message-delivery')
    def message_delivery_overview(authorization:str=Header(None),limit:int=200,offset:int=0,
                                  dispatch_status:str=None,ack_status:str=None):
        """Admin operational view separating broker dispatch from recipient acknowledgement."""
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        limit=max(1,min(limit,500)); offset=max(0,offset)
        allowed_dispatch={'NO_OUTBOX','DUPLICATE','PENDING','IN_FLIGHT','SENT','DEAD'}
        allowed_ack={'PENDING','ACKNOWLEDGED','REJECTED'}
        if dispatch_status and dispatch_status not in allowed_dispatch:
            raise HTTPException(422,'Invalid dispatch_status filter')
        if ack_status and ack_status not in allowed_ack:
            raise HTTPException(422,'Invalid ack_status filter')
        with conn() as c:
            messages=c.execute('SELECT id,recipient_member_id,tenant_id,task_id,message_type,priority,status,created_at,acked_at FROM messages ORDER BY seq DESC LIMIT ? OFFSET ?',(limit,offset)).fetchall()
            outbox=c.execute("SELECT id,event_type,payload,status,attempts,available_at,lease_until,lease_owner,last_error,created_at,sent_at,tenant_id FROM outbox WHERE event_type='message.created' ORDER BY created_at").fetchall()
        by_message={}
        malformed_count=0
        for item in outbox:
            try:
                mid=json.loads(item['payload']).get('message_id')
                if not isinstance(mid,str) or not mid: malformed_count+=1; continue
            except (TypeError,ValueError):
                malformed_count+=1; continue
            by_message.setdefault(mid,[]).append(item)
        items=[]
        counts={key:0 for key in ('NO_OUTBOX','DUPLICATE','PENDING','IN_FLIGHT','SENT','DEAD')}
        ack_counts={key:0 for key in ('PENDING','ACKNOWLEDGED','REJECTED')}
        for message in messages:
            records=by_message.get(message['id'],[])
            state='NO_OUTBOX' if not records else ('DUPLICATE' if len(records)>1 else records[0]['status'])
            if state not in counts: state='UNKNOWN'
            if state in counts: counts[state]+=1
            ack=message['status']
            if ack in ack_counts: ack_counts[ack]+=1
            if dispatch_status and state!=dispatch_status: continue
            if ack_status and ack!=ack_status: continue
            items.append({
                'message_id':message['id'],'recipient_member_id':message['recipient_member_id'],
                'tenant_id':message['tenant_id'],'task_id':message['task_id'],
                'message_type':message['message_type'],'priority':message['priority'],
                'ack_status':ack,'created_at':message['created_at'],'acked_at':message['acked_at'],
                'dispatch_status':state,'dispatch_records':[{
                    'outbox_id':row['id'],'status':row['status'],'attempts':row['attempts'],
                    'available_at':row['available_at'],'lease_until':row['lease_until'],
                    'lease_owner':row['lease_owner'],'last_error':row['last_error'],
                    'created_at':row['created_at'],'sent_at':row['sent_at']
                } for row in records]
            })
        return {'items':items,'count':len(items),'limit':limit,'offset':offset,
                'dispatch_counts':counts,'ack_counts':ack_counts,
                'malformed_outbox_records_seen':malformed_count,
                'semantics':{'SENT':'Broker dispatch completed; recipient acknowledgement is tracked separately in ack_status.',
                             'ACKNOWLEDGED':'Recipient explicitly acknowledged the message.',
                             'REJECTED':'Recipient explicitly rejected the message.'}}
    
    @app.get('/api/v1/admin/message-delivery-integrity')
    def message_delivery_integrity(authorization:str=Header(None),limit:int=5000):
        """Read-only reconciliation of durable messages and their outbox dispatch records."""
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        limit=max(1,min(limit,10000))
        with conn() as c:
            messages=c.execute('SELECT id,recipient_member_id,tenant_id,task_id FROM messages ORDER BY seq LIMIT ?',(limit+1,)).fetchall()
            outbox=c.execute("SELECT id,event_type,payload,tenant_id,status FROM outbox WHERE event_type='message.created' ORDER BY created_at LIMIT ?",(limit+1,)).fetchall()
        truncated=len(messages)>limit or len(outbox)>limit
        messages=messages[:limit]; outbox=outbox[:limit]
        by_message={}
        malformed=[]; orphaned=[]; tenant_mismatch=[]; recipient_mismatch=[]; task_mismatch=[]
        known={row['id']:row for row in messages}
        for item in outbox:
            try:
                payload=json.loads(item['payload'])
                message_id=payload.get('message_id')
                if not isinstance(message_id,str) or not message_id:
                    malformed.append(item['id']); continue
            except (TypeError,ValueError):
                malformed.append(item['id']); continue
            by_message.setdefault(message_id,[]).append(item)
            message=known.get(message_id)
            if not message:
                orphaned.append(item['id']); continue
            if item['tenant_id'] != message['tenant_id']:
                tenant_mismatch.append(item['id'])
            if payload.get('recipient_member_id') != message['recipient_member_id']:
                recipient_mismatch.append(item['id'])
            if payload.get('task_id') != message['task_id']:
                task_mismatch.append(item['id'])
        missing=[mid for mid in known if mid not in by_message]
        duplicates={mid:[x['id'] for x in rows] for mid,rows in by_message.items() if len(rows)>1}
        issues={
            'messages_without_outbox':missing,
            'duplicate_outbox_by_message':duplicates,
            'orphaned_outbox':orphaned,
            'malformed_outbox':malformed,
            'tenant_mismatch_outbox':tenant_mismatch,
            'recipient_mismatch_outbox':recipient_mismatch,
            'task_mismatch_outbox':task_mismatch,
        }
        counts={key:(len(value) if isinstance(value,list) else len(value)) for key,value in issues.items()}
        return {'checked_messages':len(messages),'checked_message_outbox':len(outbox),'truncated':truncated,
                'healthy':not any(counts.values()) and not truncated,'issue_counts':counts,'issues':issues,
                'semantics':'Read-only structural reconciliation; SENT means broker dispatch completed, not recipient ACK.'}
    
    @app.post('/api/v1/admin/outbox/{outbox_id}/replay')
    def replay_dead_outbox(outbox_id:str,body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        reason=str(body.get('reason','')).strip()
        if not reason or len(reason)>1000: raise HTTPException(422,'A replay reason (1-1000 characters) is required')
        with conn() as c:
            row=c.execute("SELECT tenant_id,status FROM outbox WHERE id=?",(outbox_id,)).fetchone()
            if not row: raise HTTPException(404,'Outbox item not found')
            if row['status']!='DEAD': raise HTTPException(409,'Only DEAD outbox items can be replayed')
            stamp=now()
            cur=c.execute("UPDATE outbox SET status='PENDING',attempts=0,available_at=?,lease_until=NULL,lease_owner=NULL,lease_token=NULL,last_error=NULL,sent_at=NULL WHERE id=? AND status='DEAD'",(stamp,outbox_id))
            if not cur.rowcount: raise HTTPException(409,'Outbox item changed; refresh and retry')
            event(c,'outbox.dead.replayed',a['id'],None,{'outbox_id':outbox_id,'reason':reason},tenant_override=row['tenant_id'])
        return {'id':outbox_id,'status':'PENDING','replayed':True}

    return {"project_message_delivery_health": project_message_delivery_health}
