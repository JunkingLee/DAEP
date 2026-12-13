"""Project work health and coordination read APIs."""
from fastapi import Header


def register_project_operations_routes(app, conn, actor, require_project_access):
    @app.get('/api/v1/projects/{pid}/work-health')
    def project_work_health(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            rows=c.execute("""SELECT w.id,w.parent_task_id,w.child_task_id,w.correlation_id,w.assignee_member_id,w.agent_name,
                w.sla_due_at,w.risk_state,w.needs_attention,t.title,t.status AS task_status,t.progress,t.updated_at
                FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id
                WHERE w.project_id=? AND w.status='ACTIVE' ORDER BY w.created_at""",(pid,)).fetchall()
            counts={}
            items=[]
            for row in rows:
                risk=row['risk_state']; counts[risk]=counts.get(risk,0)+1
                blockers=c.execute("""SELECT d.depends_on_task_id,t.title,t.status FROM dependencies d
                    JOIN tasks t ON t.id=d.depends_on_task_id WHERE d.task_id=? AND t.status!='DONE'""",(row['child_task_id'],)).fetchall()
                items.append({'work_package_id':row['id'],'parent_task_id':row['parent_task_id'],'child_task_id':row['child_task_id'],
                    'correlation_id':row['correlation_id'],'title':row['title'],'task_status':row['task_status'],'progress':row['progress'],
                    'assignee_member_id':row['assignee_member_id'],'agent_name':row['agent_name'],'sla_due_at':row['sla_due_at'],
                    'risk_state':risk,'needs_attention':bool(row['needs_attention']),'blocking_dependencies':[dict(x) for x in blockers],
                    'last_activity_at':row['updated_at']})
            total=len(items); at_risk=sum(counts.get(k,0) for k in ('OVERDUE','BLOCKED_DEPENDENCY','STALLED'))
            return {'project_id':pid,'work_package_count':total,'at_risk_count':at_risk,
                'health_score':round(100*(total-at_risk)/total) if total else 100,
                'risk_counts':counts,'items':items}
    
    @app.get('/api/v1/projects/{pid}/coordination')
    def project_coordination_center(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            packages=c.execute("""SELECT w.id AS work_package_id,w.parent_task_id,w.child_task_id,w.assignee_member_id,w.agent_name,
                w.sla_due_at,w.risk_state,w.needs_attention,w.stall_reason,w.stalled_at,t.title,t.status AS task_status,
                t.progress,t.updated_at,m.name AS assignee_name
                FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id
                LEFT JOIN members m ON m.id=w.assignee_member_id
                WHERE w.project_id=? AND w.status='ACTIVE'
                AND (w.needs_attention=1 OR w.risk_state IN ('OVERDUE','BLOCKED_DEPENDENCY','STALLED','IN_REVIEW'))
                ORDER BY CASE w.risk_state WHEN 'OVERDUE' THEN 0 WHEN 'STALLED' THEN 1 WHEN 'BLOCKED_DEPENDENCY' THEN 2 WHEN 'IN_REVIEW' THEN 3 ELSE 4 END,w.updated_at""",(pid,)).fetchall()
            package_items=[]
            for row in packages:
                blockers=c.execute("""SELECT d.depends_on_task_id,t.title,t.status FROM dependencies d
                    JOIN tasks t ON t.id=d.depends_on_task_id WHERE d.task_id=? AND t.status!='DONE'""",(row['child_task_id'],)).fetchall()
                agent=c.execute('SELECT status,last_seen FROM project_agents WHERE project_id=? AND member_id=? AND agent_name=?',(pid,row['assignee_member_id'],row['agent_name'])).fetchone()
                package_items.append({**dict(row),'blocking_dependencies':[dict(x) for x in blockers],
                    'agent_status':agent['status'] if agent else 'NOT_REGISTERED','agent_last_seen':agent['last_seen'] if agent else None})
            unclaimed=c.execute("""SELECT t.id AS task_id,t.title,t.status,t.progress,t.updated_at
                FROM tasks t JOIN requirements r ON r.id=t.requirement_id
                LEFT JOIN assignments a ON a.task_id=t.id
                WHERE r.project_id=? AND t.status!='DONE' AND a.task_id IS NULL
                AND NOT EXISTS (SELECT 1 FROM task_work_packages w WHERE w.child_task_id=t.id AND w.status='ACTIVE')
                ORDER BY t.updated_at""",(pid,)).fetchall()
            # Build ownership arrays in Python so the coordination endpoint does not depend
            # on database-specific JSON aggregation functions.
            reviews=c.execute("""SELECT t.id AS task_id,t.title,t.progress,t.updated_at,
                (SELECT COUNT(*) FROM artifacts ar WHERE ar.task_id=t.id) AS artifact_count
                FROM tasks t JOIN requirements r ON r.id=t.requirement_id
                WHERE r.project_id=? AND t.status='REVIEW' ORDER BY t.updated_at""",(pid,)).fetchall()
            review_items=[]
            for row in reviews:
                review_item=dict(row)
                assignments=c.execute("""SELECT DISTINCT a.agent_id,ag.owner_member_id
                    FROM agent_task_assignments a JOIN agents ag ON ag.id=a.agent_id
                    WHERE a.task_id=? AND a.agent_id IS NOT NULL""",(row['task_id'],)).fetchall()
                review_item['agent_ids']=[str(x['agent_id']) for x in assignments if x['agent_id']]
                review_item['agent_owner_member_ids']=[str(x['owner_member_id']) for x in assignments if x['owner_member_id']]
                review_items.append(review_item)
            delegations=c.execute("""SELECT d.id,d.task_id,d.status,d.requester_member_id,d.recipient_member_id,
                d.agent_name,d.reason,d.created_at,d.expires_at,t.title AS task_title,
                rq.name AS requester_name,rc.name AS recipient_name
                FROM task_delegations d JOIN tasks t ON t.id=d.task_id
                JOIN members rq ON rq.id=d.requester_member_id JOIN members rc ON rc.id=d.recipient_member_id
                WHERE d.project_id=? AND d.status='PENDING' ORDER BY d.created_at""",(pid,)).fetchall()
            return {'project_id':pid,'exception_work_packages':[dict(x) for x in package_items],
                'unclaimed_tasks':[dict(x) for x in unclaimed],'pending_reviews':review_items,
                'pending_delegations':[dict(x) for x in delegations],
                'counts':{'exception_work_packages':len(package_items),'unclaimed_tasks':len(unclaimed),
                    'pending_reviews':len(reviews),'pending_delegations':len(delegations)}}
