import json
from datetime import datetime, timezone, timedelta
from fastapi import Header

def register_collaboration_reminder_route(app, conn, require_worker, begin_serialized_write, event, enqueue_member_notification):
    @app.post('/internal/v1/collaboration-grants/reminders/dispatch')
    def dispatch_collaboration_grant_reminders(authorization:str=Header(None)):
        require_worker(authorization)
        stamp=datetime.now(timezone.utc)
        stamp_text=stamp.isoformat()
        horizon=(stamp+timedelta(days=7)).isoformat()
        reminders_dispatched=0
        expired_dispatched=0
        with conn() as c:
            begin_serialized_write(c)
            rows=c.execute("""SELECT g.id grant_id,g.tenant_id,g.project_id,g.task_id,g.agent_id,
                        g.owner_member_id,g.expires_at,a.name agent_name,t.title task_title,
                        s.status session_status,p.status project_status,t.status task_status,
                        COALESCE(np.collaboration_expiry_reminders,TRUE) expiry_reminders_enabled,
                        COALESCE(np.reminder_days_json,'[7,3,1]') reminder_days_json
                 FROM agent_collaboration_grants g
                 JOIN agents a ON a.id=g.agent_id AND a.owner_member_id=g.owner_member_id AND a.status='ACTIVE'
                 JOIN members m ON m.id=g.owner_member_id AND m.tenant_id=g.tenant_id
                 JOIN projects p ON p.id=g.project_id AND p.tenant_id=g.tenant_id
                 JOIN tasks t ON t.id=g.task_id
                 JOIN agent_collaboration_sessions s ON s.id=g.session_id
                 LEFT JOIN member_notification_preferences np
                   ON np.member_id=g.owner_member_id AND np.tenant_id=g.tenant_id
                 WHERE g.status IN ('AUTHORIZED','ACCEPTED') AND g.expires_at<=?
                 ORDER BY g.expires_at""",(horizon,)).fetchall()
            for row in rows:
                remaining=(datetime.fromisoformat(row['expires_at'].replace('Z','+00:00'))-stamp).total_seconds()
                if remaining<=0:
                    cur=c.execute("""UPDATE agent_collaboration_grants SET status='EXPIRED',updated_at=?
                        WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED') AND expires_at<=?""",
                        (stamp_text,row['grant_id'],stamp_text))
                    if not cur.rowcount:
                        continue
                    event(c,'agent.collaboration_grant.expired',row['owner_member_id'],row['task_id'],
                          {'grant_id':row['grant_id'],'agent_id':row['agent_id'],'source':'worker_expiry_sweep'},
                          tenant_override=row['tenant_id'])
                    enqueue_member_notification(
                        c,row['owner_member_id'],row['tenant_id'],row['task_id'],row['project_id'],
                        'AGENT_COLLABORATION_GRANT','Agent 协作授权已过期',
                        f"Agent「{row['agent_name']}」在 Task「{row['task_title']}」的协作授权已过期。若仍需协作，请由你本人重新授权。",
                        'HIGH',f"agent-collaboration-grant:expired:{row['grant_id']}")
                    expired_dispatched+=1
                    continue
                # Do not remind about grants that cannot currently be used.
                if row['session_status']!='OPEN' or row['project_status']!='ACTIVE' or row['task_status'] in ('DONE','CANCELLED','CLOSED','ARCHIVED'):
                    continue
                if not row['expiry_reminders_enabled']:
                    continue
                try:
                    reminder_days = json.loads(row['reminder_days_json'] or '[7,3,1]')
                except (TypeError, ValueError):
                    reminder_days = [7, 3, 1]
                reminder_days = sorted(
                    {day for day in reminder_days if type(day) is int and day in (1, 3, 7)},
                    reverse=True,
                )
                window = None
                if 7 in reminder_days and remaining <= 7 * 86400 and remaining > 3 * 86400:
                    window='7d'; label='7 天内'
                elif 3 in reminder_days and remaining <= 3 * 86400 and remaining > 86400:
                    window='3d'; label='3 天内'
                elif 1 in reminder_days and remaining <= 86400:
                    window='24h'; label='24 小时内'
                if not window:
                    continue
                reminder_key=f"agent-collaboration-grant-reminder:{row['grant_id']}:{row['expires_at']}:{window}"
                if c.execute('SELECT 1 FROM events WHERE idempotency_key=?',(reminder_key,)).fetchone():
                    continue
                event(c,'agent.collaboration_grant.reminder_sent',row['owner_member_id'],row['task_id'],
                      {'grant_id':row['grant_id'],'agent_id':row['agent_id'],'expires_at':row['expires_at'],
                       'reminder_window':window},key=reminder_key,tenant_override=row['tenant_id'])
                enqueue_member_notification(
                    c,row['owner_member_id'],row['tenant_id'],row['task_id'],row['project_id'],
                    'AGENT_COLLABORATION_GRANT_REMINDER','Agent 协作授权即将到期',
                    f"Agent「{row['agent_name']}」参与 Task「{row['task_title']}」的协作授权将在{label}到期。请检查是否需要由你本人续期；系统不会自动续期或扩大授权范围。",
                    'HIGH' if window=='24h' else 'NORMAL',reminder_key+':notification')
                reminders_dispatched+=1
        return {'dispatched':reminders_dispatched+expired_dispatched,
                'reminders_dispatched':reminders_dispatched,'expired_dispatched':expired_dispatched,
                'checked':len(rows),'horizon_days':7}
    
