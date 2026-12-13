from fastapi import Header, HTTPException

def register_agent_my_tasks_route(app, conn, actor):
    @app.get('/api/v1/agents/me/tasks')
    def list_my_agent_tasks(authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='AGENT': raise HTTPException(403,'Agent Token required')
        with conn() as c:
            rows=c.execute("""SELECT x.id assignment_id,x.status assignment_status,x.created_at assigned_at,x.accepted_at,
                t.id task_id,t.title,t.description,t.status task_status,t.progress,t.updated_at,
                r.id requirement_id,r.title requirement_title,r.project_id,p.name project_name
                FROM agent_task_assignments x JOIN tasks t ON t.id=x.task_id
                JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=x.project_id
                JOIN agent_project_bindings b ON b.project_id=x.project_id AND b.agent_id=x.agent_id AND b.status='ACTIVE'
                WHERE x.agent_id=? AND x.status IN ('ASSIGNED','ACCEPTED') AND p.status='ACTIVE'
                ORDER BY x.created_at DESC""",(a['agent_id'],)).fetchall()
            return {'agent_id':a['agent_id'],'items':[dict(x) for x in rows]}
    
