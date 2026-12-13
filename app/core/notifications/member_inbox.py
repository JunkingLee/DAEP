"""Durable member inbox and broker-outbox persistence."""

import json
import uuid


def build_member_notification_enqueuer(*, now, event):
    """Build the transactional notification writer around the caller's DB transaction."""
    def enqueue_member_notification(c, recipient_member_id, tenant_id, task_id, project_id,
                                    message_type, title, content, priority='NORMAL', idempotency_key=None):
        """Persist a durable Member inbox item and its broker outbox envelope."""
        preference = c.execute(
            "SELECT collaboration_grant_events,collaboration_expiry_reminders "
            "FROM member_notification_preferences WHERE member_id=? AND tenant_id=?",
            (recipient_member_id, tenant_id),
        ).fetchone()
        if preference:
            if message_type == 'AGENT_COLLABORATION_GRANT' and not preference['collaboration_grant_events']:
                return None
            if message_type == 'AGENT_COLLABORATION_GRANT_REMINDER' and not preference['collaboration_expiry_reminders']:
                return None
        if idempotency_key and c.execute(
            'SELECT 1 FROM events WHERE idempotency_key=?', (idempotency_key,)
        ).fetchone():
            return None
        created=now()
        message_id='msg_'+uuid.uuid4().hex[:12]
        c.execute(
            'INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at,acked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            (message_id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,'PENDING',created,None),
        )
        payload={'message_id':message_id,'recipient_member_id':recipient_member_id,
                 'project_id':project_id,'task_id':task_id,'message_type':message_type,
                 'title':title,'content':content,'priority':priority}
        c.execute(
            'INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',
            ('obx_'+uuid.uuid4().hex,'message.created',json.dumps(payload),'PENDING',0,created,created,tenant_id),
        )
        event(c,'notification.queued',recipient_member_id,task_id,
              {'message_id':message_id,'message_type':message_type,'idempotency_key':idempotency_key},
              key=idempotency_key,tenant_override=tenant_id)
        return message_id

    return enqueue_member_notification
