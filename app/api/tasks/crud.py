"""Task CRUD, dependency, and Workflow-run initialization API routes."""
from __future__ import annotations
import json
import uuid
from fastapi import Header, HTTPException
from app.api.tasks.kanban_attention import kanban_attention
from app.core.schemas import RequirementIn, TaskIn, TaskDependenciesIn
from app.core.technical_acceptance import (
    ScopeIn, configure_technical_scope, lock_technical_requirement,
    public_technical_scope, task_technical_scope,
)

def register_task_crud_routes(
    app, conn, actor, require_agent_task_grant, require_task_access,
    require_project_planning_access, require_project_access, task_project,
    project_workflow_config, event, now,
):
    @app.get('/api/v1/projects/{pid}/requirements')
    def project_requirements(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            rows = c.execute('SELECT * FROM requirements WHERE project_id=? ORDER BY created_at DESC',(pid,)).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item['acceptance_criteria'] = json.loads(item['acceptance_criteria'] or '[]')
                result.append(item)
            return result
    @app.get('/api/v1/projects/{pid}/tasks')
    def project_tasks(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            rows=c.execute('SELECT t.* FROM tasks t JOIN requirements r ON r.id=t.requirement_id WHERE r.project_id=? ORDER BY t.created_at DESC',(pid,)).fetchall()
            result=[dict(raw) for raw in rows]
            assignees_by_task={}
            task_ids=[item['id'] for item in result]
            if task_ids:
                placeholders=','.join('?' for _ in task_ids)
                assignee_rows=c.execute(
                    f'SELECT a.task_id,m.id,m.name FROM assignments a '
                    f'JOIN members m ON m.id=a.member_id '
                    f'JOIN tasks t ON t.id=a.task_id '
                    f'JOIN requirements rq ON rq.id=t.requirement_id '
                    f'JOIN projects p ON p.id=rq.project_id '
                    f'WHERE a.task_id IN ({placeholders}) AND p.id=? AND m.tenant_id=p.tenant_id '
                    f'ORDER BY m.name',
                    (*task_ids,pid)
                ).fetchall()
                for assignee in assignee_rows:
                    assignees_by_task.setdefault(assignee['task_id'],[]).append(
                        {'id':assignee['id'],'name':assignee['name']}
                    )
            advice = kanban_attention(c,pid) if task_ids and a.get('actor_type') == 'MEMBER' else {}
            for item in result:
                if a.get('actor_type') == 'MEMBER':
                    snapshot = advice.get(item['id'])
                    item['kanban_attention'] = snapshot[1] if snapshot and snapshot[0] == item['status'] else {
                        "reason":None,"waiting_since":None,"completed_at":None}
                item['assignees']=assignees_by_task.get(item['id'],[])
                item['dependencies']=[x['depends_on_task_id'] for x in c.execute('SELECT depends_on_task_id FROM dependencies WHERE task_id=?',(item['id'],))]
            return result
    @app.post('/api/v1/requirements')
    def create_requirement(b:RequirementIn,authorization:str=Header(None)):
        a=actor(authorization); rid='req_'+uuid.uuid4().hex[:12]
        with conn() as c:
            project=c.execute('SELECT status FROM projects WHERE id=?',(b.project_id,)).fetchone()
            if not project: raise HTTPException(404,'Project not found')
            if project['status']=='CLOSED': raise HTTPException(409,'Project is closed')
            require_project_planning_access(c,b.project_id,a)
            c.execute('INSERT INTO requirements VALUES(?,?,?,?,?,?,?)',(rid,b.project_id,b.title,b.description,json.dumps(b.acceptance_criteria),'OPEN',now()))
        return {'id':rid,'project_id':b.project_id,'title':b.title,'status':'OPEN'}
    @app.get('/api/v1/requirements/{rid}')
    def get_requirement(rid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            r=c.execute('SELECT * FROM requirements WHERE id=?',(rid,)).fetchone()
            if r: require_project_access(c,r['project_id'],a)
            if not r: raise HTTPException(404,'Requirement not found')
            d=dict(r); d['acceptance_criteria']=json.loads(d['acceptance_criteria']); return d
    @app.post('/api/v1/tasks')
    def create_task(b:TaskIn,authorization:str=Header(None)):
        a=actor(authorization); tid='tsk_'+uuid.uuid4().hex[:12]
        with conn() as c:
            req=c.execute('SELECT * FROM requirements WHERE id=?',(b.requirement_id,)).fetchone()
            if not req: raise HTTPException(404,'Requirement not found')
            require_project_planning_access(c,req['project_id'],a)
            for dep in b.dependencies:
                if dep == tid: raise HTTPException(400,'A task cannot depend on itself')
                if not c.execute('SELECT 1 FROM tasks WHERE id=?',(dep,)).fetchone(): raise HTTPException(400,f'Unknown dependency {dep}')
                require_task_access(c,dep,a)
                if task_project(c,dep) != req['project_id']: raise HTTPException(400,'Dependencies must belong to the same project')
            task_stamp=now()
            c.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)',(tid,b.requirement_id,b.title,b.description,'READY',0,task_stamp,task_stamp))
            for mid in b.assignee_member_ids:
                member_row=c.execute('SELECT tenant_id FROM members WHERE id=?',(mid,)).fetchone()
                if not member_row: raise HTTPException(400,f'Unknown member {mid}')
                project_tenant=c.execute('SELECT tenant_id FROM projects WHERE id=?',(req['project_id'],)).fetchone()['tenant_id']
                if member_row['tenant_id'] != project_tenant: raise HTTPException(400,'Assignee belongs to a different tenant')
                c.execute('INSERT INTO assignments VALUES(?,?)',(tid,mid))
                c.execute("INSERT INTO project_members(project_id,member_id,role,work_function,joined_at) VALUES(?,?,?,'other',?) ON CONFLICT(project_id,member_id) DO NOTHING",(req['project_id'],mid,'member',now()))
            for dep in b.dependencies: c.execute('INSERT INTO dependencies VALUES(?,?)',(tid,dep))
            event(c,'task.created',a['id'],tid,{'title':b.title,'technical_acceptance_scope_version':1})
            from app.workflow.stores.runs import start_workflow_run
            project_row=c.execute('SELECT tenant_id FROM projects WHERE id=?',(req['project_id'],)).fetchone()
            if b.workflow_version_id:
                from app.workflow.runtime.versions import version_stages
                stages = version_stages(c, project_row['tenant_id'], req['project_id'], b.workflow_version_id)
            else:
                stages = project_workflow_config(c,req['project_id']).get('stages',[])
            start_workflow_run(
                c,tenant_id=project_row['tenant_id'],project_id=req['project_id'],task_id=tid,
                actor_member_id=a['id'],actor_type='MEMBER',
                stages=stages,stamp=task_stamp,workflow_version_id=b.workflow_version_id)
        return task_detail(tid,authorization)
    def task_detail(tid,authorization):
        a=actor(authorization)
        with conn() as c:
            if a.get('actor_type')=='AGENT':
                require_agent_task_grant(c,a,tid,'task.read')
            else:
                require_task_access(c,tid,a)
            r=c.execute('SELECT * FROM tasks WHERE id=?',(tid,)).fetchone()
            if not r: raise HTTPException(404,'Task not found')
            d=dict(r); d['assignees']=[dict(x) for x in c.execute('SELECT m.id,m.name FROM assignments a JOIN members m ON m.id=a.member_id JOIN tasks t ON t.id=a.task_id JOIN requirements rq ON rq.id=t.requirement_id JOIN projects p ON p.id=rq.project_id WHERE a.task_id=? AND m.tenant_id=p.tenant_id',(tid,))]; d['dependencies']=[x['depends_on_task_id'] for x in c.execute('SELECT depends_on_task_id FROM dependencies WHERE task_id=?',(tid,))]
            d['technical_acceptance'] = public_technical_scope(task_technical_scope(c,tid))
            if a.get('actor_type') != 'AGENT':
                project = c.execute("""SELECT p.id,p.tenant_id FROM requirements r
                    JOIN projects p ON p.id=r.project_id WHERE r.id=?""",
                    (d['requirement_id'],)).fetchone()
                if project:
                    run = c.execute("""SELECT id,status,current_stage_key,workflow_version_id,workflow_snapshot_json
                        FROM workflow_runs WHERE tenant_id=? AND project_id=? AND task_id=?
                        ORDER BY started_at DESC,id DESC LIMIT 1""",
                        (project['tenant_id'],project['id'],tid)).fetchone()
                    context = {'kind':'legacy','project_id':project['id']}
                    if run and run['workflow_version_id']:
                        stage_key = run['current_stage_key']
                        stage_name = stage_key
                        try:
                            stages = json.loads(run['workflow_snapshot_json'])
                            if isinstance(stages, list):
                                stage = next((item for item in stages
                                    if isinstance(item,dict) and item.get('key')==stage_key), {})
                                if isinstance(stage.get('name'), str) and stage['name'].strip():
                                    stage_name = stage['name']
                        except (TypeError, ValueError):
                            pass  # Keep the published context, not the legacy controls.
                        context = {'kind':'published','project_id':project['id'],'run_id':run['id'],
                            'run_status':run['status'],'workflow_version_id':run['workflow_version_id'],
                            'current_stage_key':stage_key,'current_stage_name':stage_name}
                    d['workflow_context'] = context
            return d
    @app.get('/api/v1/tasks/{tid}')
    def get_task(tid:str,authorization:str=Header(None)): return task_detail(tid,authorization)
    @app.put('/api/v1/tasks/{tid}/technical-acceptance-scope')
    def set_technical_acceptance_scope(tid: str, b: ScopeIn, authorization: str = Header(None)):
        a = actor(authorization)
        if a.get('actor_type') != 'MEMBER':
            raise HTTPException(403, 'Human project manager required')
        with conn() as c:
            require_task_access(c, tid, a)
            pid = task_project(c, tid)
            if not pid:
                raise HTTPException(404, 'Task not found')
            require_project_access(c, pid, a, write=True)
            lock_technical_requirement(c, tid)
            if not c.execute('SELECT id FROM tasks WHERE id=? FOR UPDATE', (tid,)).fetchone():
                raise HTTPException(404, 'Task not found')
            return configure_technical_scope(c, tid, task_technical_scope(c, tid), b, a['id'], event)

    @app.put('/api/v1/tasks/{tid}/dependencies')
    def update_task_dependencies(tid:str,b:TaskDependenciesIn,authorization:str=Header(None)):
        a=actor(authorization)
        if len(set(b.dependencies)) != len(b.dependencies): raise HTTPException(400,'Duplicate dependencies are not allowed')
        with conn() as c:
            require_task_access(c,tid,a)
            project_id=task_project(c,tid)
            require_project_access(c,project_id,a,write=True)
            for dep in b.dependencies:
                if dep == tid: raise HTTPException(400,'A task cannot depend on itself')
                if task_project(c,dep) != project_id: raise HTTPException(400,'Dependencies must belong to the same project')
                require_task_access(c,dep,a)
                pending=[dep]; visited=set()
                while pending:
                    current=pending.pop()
                    if current == tid: raise HTTPException(409,'Dependency would create a cycle')
                    if current in visited: continue
                    visited.add(current)
                    pending.extend(x['depends_on_task_id'] for x in c.execute('SELECT depends_on_task_id FROM dependencies WHERE task_id=?',(current,)).fetchall())
            c.execute('DELETE FROM dependencies WHERE task_id=?',(tid,))
            for dep in b.dependencies: c.execute('INSERT INTO dependencies(task_id,depends_on_task_id) VALUES(?,?)',(tid,dep))
            event(c,'task.dependencies.updated',a['id'],tid,{'dependencies':b.dependencies})
        return task_detail(tid,authorization)
