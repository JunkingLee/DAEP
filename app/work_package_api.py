from datetime import datetime, timezone
import json, time, uuid
from fastapi import HTTPException, Header
from app.schemas import WorkPackageIn


def register_work_package_routes(app, conn, actor, begin_serialized_write, require_task_access, require_project_access,
    task_project, is_admin, event, now, work_package_status, scan_work_package_health,
    scan_stalled_work_packages, reassign_work_package, sync_work_package_parent):
    @app.post('/api/v1/tasks/{parent_id}/work-packages')
    def create_work_package(parent_id:str,b:WorkPackageIn,authorization:str=Header(None)):
        a=actor(authorization); child_id='tsk_'+uuid.uuid4().hex[:12]; package_id='wpk_'+uuid.uuid4().hex
        agent_name=b.agent_name.strip()
        if not agent_name: raise HTTPException(422,'agent_name must not be blank')
        with conn() as c:
            require_task_access(c,parent_id,a)
            project_id=task_project(c,parent_id)
            require_project_access(c,project_id,a,write=True)
            project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(project_id,)).fetchone()
            member=c.execute('SELECT tenant_id FROM members WHERE id=?',(b.assignee_member_id,)).fetchone()
            if not member or member['tenant_id']!=project['tenant_id']: raise HTTPException(404,'Assignee not found in this tenant')
            if not c.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(project_id,b.assignee_member_id)).fetchone(): raise HTTPException(400,'Assignee is not a project member')
            agent=c.execute('SELECT status,last_seen FROM project_agents WHERE project_id=? AND member_id=? AND agent_name=?',(project_id,b.assignee_member_id,agent_name)).fetchone()
            if not agent: raise HTTPException(404,'Assignee Agent is not registered in this project')
            if agent['status']=='OFFLINE' or agent['last_seen'] < datetime.fromtimestamp(time.time()-120,timezone.utc).isoformat(): raise HTTPException(409,'Assignee Agent presence is offline or stale')
            for dep in b.dependencies:
                if dep==parent_id or not c.execute('SELECT 1 FROM tasks WHERE id=?',(dep,)).fetchone(): raise HTTPException(400,'Invalid dependency')
                require_task_access(c,dep,a)
                if task_project(c,dep)!=project_id: raise HTTPException(400,'Dependencies must belong to the same project')
            req=c.execute('SELECT r.id FROM tasks t JOIN requirements r ON r.id=t.requirement_id WHERE t.id=?',(parent_id,)).fetchone()
            if not req: raise HTTPException(409,'Create a requirement before adding work packages')
            stamp=now()
            c.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)',(child_id,req['id'],b.title,b.description,'READY',0,stamp,stamp))
            c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(child_id,b.assignee_member_id))
            for dep in b.dependencies: c.execute('INSERT INTO dependencies(task_id,depends_on_task_id) VALUES(?,?)',(child_id,dep))
            correlation_id='corr_'+uuid.uuid4().hex
            sla_due_at=datetime.fromtimestamp(datetime.fromisoformat(stamp).timestamp()+b.sla_seconds,timezone.utc).isoformat() if b.sla_seconds else None
            c.execute('INSERT INTO task_work_packages(id,parent_task_id,child_task_id,project_id,tenant_id,assignee_member_id,agent_name,status,created_at,updated_at,correlation_id,sla_due_at,risk_state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(package_id,parent_id,child_id,project_id,project['tenant_id'],b.assignee_member_id,agent_name,'ACTIVE',stamp,stamp,correlation_id,sla_due_at,'ON_TRACK'))
            mid='msg_'+uuid.uuid4().hex[:12]
            title='Work package assigned: '+b.title
            content=json.dumps({'work_package_id':package_id,'correlation_id':correlation_id,'parent_task_id':parent_id,'task_id':child_id,'agent_name':agent_name,'title':b.title,'sla_due_at':sla_due_at},ensure_ascii=False)
            c.execute('INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at,acked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(mid,b.assignee_member_id,project['tenant_id'],child_id,'WORK_PACKAGE_ASSIGNED',title,content,'HIGH','PENDING',stamp,None))
            payload={'message_id':mid,'recipient_member_id':b.assignee_member_id,'project_id':project_id,'task_id':child_id,'message_type':'WORK_PACKAGE_ASSIGNED','title':title,'content':content,'priority':'HIGH'}
            c.execute('INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',('obx_'+uuid.uuid4().hex,'message.created',json.dumps(payload),'PENDING',0,stamp,stamp,project['tenant_id']))
            event(c,'task.work_package.created',a['id'],parent_id,{'work_package_id':package_id,'correlation_id':correlation_id,'child_task_id':child_id,'assignee_member_id':b.assignee_member_id,'agent_name':agent_name,'sla_due_at':sla_due_at,'sla_seconds':b.sla_seconds})
        return {'id':package_id,'correlation_id':correlation_id,'parent_task_id':parent_id,'task_id':child_id,'assignee_member_id':b.assignee_member_id,'agent_name':agent_name,'status':'ACTIVE','sla_due_at':sla_due_at,'risk_state':'ON_TRACK','message_id':mid}
        \n\n    @app.get('/api/v1/tasks/{parent_id}/work-packages')
    def list_work_packages(parent_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_task_access(c,parent_id,a)
            rows=c.execute('SELECT w.*,t.title,t.description,t.status AS task_status,t.progress,t.updated_at AS task_updated_at FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id WHERE w.parent_task_id=? ORDER BY w.created_at',(parent_id,)).fetchall()
            result=[]
            for raw in rows:
                row=dict(raw)
                row['artifacts']=[dict(x) for x in c.execute('SELECT id,artifact_type,uri,commit_sha,created_at FROM artifacts WHERE task_id=? ORDER BY created_at',(row['child_task_id'],))]
                result.append(row)
            return result
        \n\n    @app.post('/api/v1/projects/{pid}/work-packages/scan-health')
    def scan_project_work_health(pid:str,authorization:str=Header(None)):
        a=actor(authorization); stamp=now()
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            rows=c.execute("""SELECT w.id,w.parent_task_id,w.child_task_id,w.correlation_id,w.sla_due_at,w.risk_state,w.needs_attention,
            t.title,t.status AS task_status FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id
            WHERE w.project_id=? AND w.status='ACTIVE' ORDER BY w.created_at""",(pid,)).fetchall()
            changed=[]; counts={'ON_TRACK':0,'OVERDUE':0,'BLOCKED_DEPENDENCY':0,'STALLED':0,'IN_REVIEW':0,'COMPLETED':0}
            for row in rows:
                blockers=c.execute("""SELECT d.depends_on_task_id,t.title,t.status FROM dependencies d
                    JOIN tasks t ON t.id=d.depends_on_task_id WHERE d.task_id=? AND t.status!='DONE'""",(row['child_task_id'],)).fetchall()
                if row['task_status']=='DONE': risk='COMPLETED'
                elif row['task_status']=='REVIEW': risk='IN_REVIEW'
                elif blockers: risk='BLOCKED_DEPENDENCY'
                elif row['needs_attention']: risk='STALLED'
                elif row['sla_due_at'] and row['sla_due_at']<=stamp: risk='OVERDUE'
                else: risk='ON_TRACK'
                if risk!=row['risk_state']:
                    c.execute('UPDATE task_work_packages SET risk_state=?,updated_at=? WHERE id=?',(risk,stamp,row['id']))
                    detail={'work_package_id':row['id'],'correlation_id':row['correlation_id'],'child_task_id':row['child_task_id'],'previous_risk_state':row['risk_state'],'risk_state':risk,'sla_due_at':row['sla_due_at'],'blocking_dependencies':[dict(x) for x in blockers]}
                    event(c,'task.work_package.risk_changed',a['id'],row['parent_task_id'],detail)
                    changed.append(detail)
                counts[risk]=counts.get(risk,0)+1
            return {'project_id':pid,'scanned_count':len(rows),'changed_count':len(changed),'risk_counts':counts,'changes':changed}
        \n\n    @app.post('/api/v1/projects/{pid}/work-packages/scan-stalled')
    def scan_stalled_work_packages(pid:str,b:WorkPackageScanIn,authorization:str=Header(None)):
        a=actor(authorization)
        cutoff=datetime.fromtimestamp(time.time()-b.stale_after_seconds,timezone.utc).isoformat()
        stamp=now()
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            rows=c.execute("""SELECT w.id,w.parent_task_id,w.child_task_id,w.assignee_member_id,t.status,t.updated_at,t.title
            FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id
            WHERE w.project_id=? AND w.status='ACTIVE' AND w.needs_attention=0
            AND t.status IN ('READY','IN_PROGRESS','BLOCKED') AND t.updated_at<=?""",(pid,cutoff)).fetchall()
            marked=[]
            for row in rows:
                reason=f"No task activity for at least {b.stale_after_seconds} seconds"
                changed=c.execute('UPDATE task_work_packages SET needs_attention=1,stalled_at=?,stall_reason=?,updated_at=? WHERE id=? AND needs_attention=0',(stamp,reason,stamp,row['id']))
                if changed.rowcount:
                    event(c,'task.work_package.stalled',a['id'],row['parent_task_id'],{'work_package_id':row['id'],'correlation_id':c.execute('SELECT correlation_id FROM task_work_packages WHERE id=?',(row['id'],)).fetchone()['correlation_id'],'child_task_id':row['child_task_id'],'assignee_member_id':row['assignee_member_id'],'stalled_at':stamp,'reason':reason})
                    marked.append({'work_package_id':row['id'],'child_task_id':row['child_task_id'],'title':row['title'],'task_status':row['status'],'assignee_member_id':row['assignee_member_id'],'stalled_at':stamp,'reason':reason})
        return {'project_id':pid,'stale_after_seconds':b.stale_after_seconds,'marked_count':len(marked),'items':marked}
        \n\n    @app.post('/api/v1/work-packages/{package_id}/reassign')
    def reassign_work_package(package_id:str,b:WorkPackageReassignIn,authorization:str=Header(None)):
        a=actor(authorization); agent_name=b.agent_name.strip()
        if not agent_name: raise HTTPException(422,'agent_name must not be blank')
        with conn() as c:
            begin_serialized_write(c)
            package_sql='SELECT * FROM task_work_packages WHERE id=?'
            if DATABASE_URL.startswith(('postgresql://','postgres://')): package_sql += ' FOR UPDATE'
            package=c.execute(package_sql,(package_id,)).fetchone()
            if not package: raise HTTPException(404,'Work package not found')
            require_project_access(c,package['project_id'],a,write=True)
            if package['status']!='ACTIVE': raise HTTPException(409,'Only active work packages can be reassigned')
            if not package['needs_attention']: raise HTTPException(409,'Work package must be marked stalled before reassignment')
            if package['assignee_member_id']==b.assignee_member_id and package['agent_name']==agent_name:
                raise HTTPException(400,'Choose a different assignee or Agent')
            project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(package['project_id'],)).fetchone()
            member=c.execute('SELECT tenant_id FROM members WHERE id=?',(b.assignee_member_id,)).fetchone()
            if not member or member['tenant_id']!=project['tenant_id']: raise HTTPException(404,'New assignee not found in this tenant')
            if not c.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(package['project_id'],b.assignee_member_id)).fetchone():
                raise HTTPException(400,'New assignee is not a project member')
            agent=c.execute('SELECT status,last_seen FROM project_agents WHERE project_id=? AND member_id=? AND agent_name=?',(package['project_id'],b.assignee_member_id,agent_name)).fetchone()
            cutoff=datetime.fromtimestamp(time.time()-120,timezone.utc).isoformat()
            if not agent: raise HTTPException(404,'New assignee Agent is not registered in this project')
            if agent['status']=='OFFLINE' or agent['last_seen']<cutoff: raise HTTPException(409,'New assignee Agent presence is offline or stale')
            stamp=now()
            agent_assignment_sql="""SELECT id,agent_id,status FROM agent_task_assignments
                WHERE task_id=? AND project_id=? AND status IN ('ASSIGNED','ACCEPTED')"""
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                agent_assignment_sql += ' FOR UPDATE'
            active_agent_assignments=c.execute(agent_assignment_sql,
                (package['child_task_id'],package['project_id'])).fetchall()
            revoked_agent_assignment_count=0
            for agent_assignment in active_agent_assignments:
                changed=c.execute("""UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=?
                    WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",
                    (stamp,stamp,agent_assignment['id'])).rowcount
                if changed:
                    revoked_agent_assignment_count+=1
                    event(c,'task.agent_assignment_revoked',a['id'],package['parent_task_id'],{
                        'assignment_id':agent_assignment['id'],'agent_id':agent_assignment['agent_id'],
                        'task_id':package['child_task_id'],'work_package_id':package_id,
                        'previous_status':agent_assignment['status'],'reason':'work_package_reassigned',
                        'takeover_reason':b.reason})
            from app.main import _lock_agent_policy_task
            _lock_agent_policy_task(c,package['child_task_id'])
            _revoke_task_agent_grants_for_assignee_change(c,package['child_task_id'],a['id'],'Human task assignee changed',stamp,assignee_member_id=package['assignee_member_id'])
            c.execute('DELETE FROM assignments WHERE task_id=? AND member_id=?',(package['child_task_id'],package['assignee_member_id']))
            c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(package['child_task_id'],b.assignee_member_id))
            c.execute('UPDATE task_work_packages SET assignee_member_id=?,agent_name=?,needs_attention=0,stalled_at=NULL,stall_reason=NULL,updated_at=? WHERE id=?',(b.assignee_member_id,agent_name,stamp,package_id))
            c.execute('UPDATE tasks SET updated_at=? WHERE id=?',(stamp,package['child_task_id']))
            mid='msg_'+uuid.uuid4().hex[:12]
            title='Work package reassigned: '+package['child_task_id']
            content=json.dumps({'work_package_id':package_id,'correlation_id':package['correlation_id'],'parent_task_id':package['parent_task_id'],'task_id':package['child_task_id'],'previous_assignee_member_id':package['assignee_member_id'],'assignee_member_id':b.assignee_member_id,'agent_name':agent_name,'reason':b.reason},ensure_ascii=False)
            c.execute('INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at,acked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(mid,b.assignee_member_id,project['tenant_id'],package['child_task_id'],'WORK_PACKAGE_REASSIGNED',title,content,'HIGH','PENDING',stamp,None))
            payload={'message_id':mid,'recipient_member_id':b.assignee_member_id,'project_id':package['project_id'],'task_id':package['child_task_id'],'message_type':'WORK_PACKAGE_REASSIGNED','title':title,'content':content,'priority':'HIGH'}
            c.execute('INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',('obx_'+uuid.uuid4().hex,'message.created',json.dumps(payload),'PENDING',0,stamp,stamp,project['tenant_id']))
            eid=event(c,'task.work_package.reassigned',a['id'],package['parent_task_id'],{'work_package_id':package_id,'correlation_id':package['correlation_id'],'child_task_id':package['child_task_id'],'previous_assignee_member_id':package['assignee_member_id'],'assignee_member_id':b.assignee_member_id,'previous_agent_name':package['agent_name'],'agent_name':agent_name,'reason':b.reason})
        return {'work_package_id':package_id,'task_id':package['child_task_id'],'assignee_member_id':b.assignee_member_id,'agent_name':agent_name,'needs_attention':False,'revoked_agent_assignment_count':revoked_agent_assignment_count,'message_id':mid,'event_id':eid}

