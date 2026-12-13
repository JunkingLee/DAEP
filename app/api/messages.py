import uuid
from fastapi import Header, HTTPException
from app.core.schemas import MessageIn

def register_message_route(app, conn, actor, require_member_actor, require_task_access, task_project, require_project_access, is_admin, now, event):
    def send_message(b:MessageIn,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        mid='msg_'+uuid.uuid4().hex[:12]
        with conn() as c:
            if not c.execute('SELECT 1 FROM members WHERE id=?',(b.recipient_member_id,)).fetchone(): raise HTTPException(404,'Recipient not found')
            if b.task_id:
                require_task_access(c,b.task_id,a)
                pid=task_project(c,b.task_id)
                if b.project_id and b.project_id != pid: raise HTTPException(400,'project_id does not match task')
            else: pid=b.project_id
            if not pid and not is_admin(a): raise HTTPException(400,'project_id is required for project-scoped messages')
            if pid:
                require_project_access(c,pid,a)
                recipient=c.execute('SELECT tenant_id FROM members WHERE id=?',(b.recipient_member_id,)).fetchone()
                project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
                if recipient and recipient['tenant_id'] != project['tenant_id']: raise HTTPException(400,'Recipient belongs to a different tenant')
                if not is_admin(a) and not c.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(pid,b.recipient_member_id)).fetchone(): raise HTTPException(400,'Recipient is not a project member')
            created=now()
            message_tenant=(c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()['tenant_id'] if pid else c.execute('SELECT tenant_id FROM members WHERE id=?',(b.recipient_member_id,)).fetchone()['tenant_id'])
            c.execute('INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at,acked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(mid,b.recipient_member_id,message_tenant,b.task_id,b.message_type,b.title,b.content,b.priority,'PENDING',created,None))
            payload={'message_id':mid,'recipient_member_id':b.recipient_member_id,'project_id':pid,'task_id':b.task_id,'message_type':b.message_type,'title':b.title,'content':b.content,'priority':b.priority}
            c.execute('INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',('obx_'+uuid.uuid4().hex,'message.created',json.dumps(payload),'PENDING',0,created,created,message_tenant))
            event(c,'message.created',a['id'],b.task_id,{'message_id':mid,'recipient':b.recipient_member_id},tenant_override=message_tenant)
        return {'id':mid,'status':'PENDING'}
    def require_worker(authorization):
        if not authorization or not authorization.startswith('Bearer '):
            raise HTTPException(401,'Worker bearer token required')
        supplied=authorization[7:]
