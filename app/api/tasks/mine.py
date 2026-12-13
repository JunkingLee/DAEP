"""Current member task listing API."""

from fastapi import Header, HTTPException


def register_my_task_routes(app, conn, actor):
    @app.get('/api/v1/me/tasks')
    def my_tasks(authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT':
            raise HTTPException(403,'Use /api/v1/agents/me/tasks for Agent assignments')
        with conn() as c: return [dict(x) for x in c.execute('SELECT t.* FROM tasks t JOIN assignments s ON s.task_id=t.id JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id WHERE s.member_id=? AND p.tenant_id=? ORDER BY t.created_at DESC',(a['id'],a.get('tenant_id','tenant-default')))]
