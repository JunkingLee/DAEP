import json, uuid
from fastapi import HTTPException, Header

from app.api.artifacts.decisions import register_artifact_decisions, require_pinned_context
from app.api.artifacts.manual_rework import (
    latest_task_run_id, list_manual_reworks, register_manual_rework_route, validate_manual_rework_link,
)
from app.core.quality.artifacts import assess_artifact_quality
from app.core.schemas import ArtifactIn


from app.core.technical_acceptance import (
    artifact_technical_manifest, lock_technical_requirement, require_confirmed_technical_delivery, review_blockers,
    submission_manifest, task_technical_scope, validate_technical_decision,
)


def register_artifact_review_routes(
    app, conn, actor, begin_serialized_write, require_task_access,
    require_agent_task_grant, task_project, is_admin, artifact_quality_policy_snapshot,
    artifact_version_quality, record_project_quality_risks, ensure_task_regressions,
    event, enforce_required_artifact_types, enforce_task_quality_stage,
    enforce_task_risk_resolution, enforce_agent_execution_acceptance,
    active_workflow_run_stages, project_workflow_config, enforce_workflow_transition,
    enforce_workflow_exit, enforce_workflow_stage, _close_task_agent_grants,
    record_human_task_completion, record_task_review_rejection_stage,
    sync_work_package_parent, database_url, now, require_project_access,
):
    def _agent_owner_review_authority(c, member_id, task_id, agent_id=None, task_level=False):
        """Agent owners may review only work attributable to their own Agent identity."""
        if not task_level and not agent_id:
            return False
        if agent_id:
            row=c.execute(
                "SELECT 1 FROM agents WHERE id=? AND owner_member_id=?",
                (agent_id,member_id),
            ).fetchone()
            return bool(row)
        row=c.execute("""SELECT 1 FROM agents ag
            WHERE ag.owner_member_id=? AND (
                EXISTS (
                    SELECT 1 FROM artifact_versions v
                    WHERE v.task_id=? AND v.agent_id=ag.id
                ) OR EXISTS (
                    SELECT 1 FROM agent_task_assignments ata
                    WHERE ata.task_id=? AND ata.agent_id=ag.id
                      AND ata.status IN ('ASSIGNED','ACCEPTED','COMPLETED')
                )
            ) LIMIT 1""",(member_id,task_id,task_id)).fetchone()
        return bool(row)
    
    

    def task_review_authorization(c, pid, tid, member):
        if member.get('actor_type') != 'MEMBER':
            return None
        if is_admin(member):
            return 'PLATFORM_ADMIN'
        if _agent_owner_review_authority(c, member['id'], tid, task_level=True):
            return 'AGENT_OWNER'
        row = c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',
                        (pid, member['id'])).fetchone()
        if row and row['role'] in ('owner', 'manager', 'reviewer'):
            return 'PROJECT_ROLE'
        return None

    def artifact_review_authorization(c, pid, tid, agent_id, member):
        if is_admin(member):
            return 'PLATFORM_ADMIN'
        if _agent_owner_review_authority(c, member['id'], tid, agent_id):
            return 'AGENT_OWNER'
        role = c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',
                         (pid, member['id'])).fetchone()
        return 'PROJECT_ROLE' if role and role['role'] in ('owner','manager','reviewer') else None

    register_artifact_decisions(app, conn, actor, require_project_access, artifact_review_authorization)
    register_manual_rework_route(app, conn, actor, require_task_access, artifact_review_authorization, event, now)

    @app.get('/api/v1/tasks/{tid}/artifact-quality')
    def task_artifact_quality(tid: str, authorization: str = Header(None)):
        a = actor(authorization)
        with conn() as c:
            if a.get('actor_type') == 'AGENT':
                require_agent_task_grant(c, a, tid, 'task.read')
            else:
                require_task_access(c, tid, a)
            rows = c.execute("""SELECT v.id AS artifact_version_id,v.version_number,v.review_status,v.quality_policy_snapshot,
                a.id AS artifact_id,a.artifact_type,a.uri,a.commit_sha,a.metadata
                FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
                WHERE v.task_id=? ORDER BY v.version_number DESC""", (tid,)).fetchall()
            reports = []
            for raw in rows:
                item = dict(raw)
                try:
                    metadata = json.loads(item.get('metadata') or '{}')
                except Exception:
                    metadata = {}
                try:
                    snapshot = json.loads(item.get('quality_policy_snapshot') or '')
                except Exception:
                    snapshot = None
                report = assess_artifact_quality(
                    item.get('artifact_type'), item.get('uri'), item.get('commit_sha'), metadata,
                    policy=(snapshot.get('policy') if isinstance(snapshot, dict) else None),
                )
                if isinstance(snapshot, dict):
                    report['policy_snapshot'] = snapshot
                reports.append({
                    'artifact_version_id': item['artifact_version_id'],
                    'version_number': item['version_number'],
                    'review_status': item['review_status'],
                    'artifact_type': item['artifact_type'],
                    'quality': report,
                })
            latest = reports[0] if reports else None
            return {
                'task_id': tid,
                'artifact_count': len(reports),
                'latest': latest,
                'versions': reports,
                'quality_gate': 'NOT_EVALUATED' if not latest else latest['quality']['status'],
            }

    @app.post('/api/v1/tasks/{tid}/artifacts')
    def artifact(tid: str, b: ArtifactIn, authorization: str = Header(None)):
        a = actor(authorization)
        aid = 'art_' + uuid.uuid4().hex[:12]
        with conn() as c:
            begin_serialized_write(c)
            if a.get('actor_type') == 'AGENT':
                require_agent_task_grant(c, a, tid, 'task.artifact.submit')
            else:
                require_task_access(c, tid, a, assigned_only=True)
            lock_technical_requirement(c, tid)
            task_sql = 'SELECT id FROM tasks WHERE id=?'
            if database_url.startswith(('postgresql://', 'postgres://')):
                task_sql += ' FOR UPDATE'
            if not c.execute(task_sql, (tid,)).fetchone():
                raise HTTPException(404, 'Task not found')
            project_row = c.execute(
                'SELECT p.id AS project_id,p.tenant_id,t.status FROM tasks t JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id WHERE t.id=?',
                (tid,),
            ).fetchone()
            tenant = project_row['tenant_id']
            project_id = project_row['project_id']
            if b.manual_rework_id:
                validate_manual_rework_link(c, b.manual_rework_id, tenant, project_id, tid, a)
            quality_snapshot = artifact_quality_policy_snapshot(c, project_id, project_row['status'])
            wp = c.execute('SELECT correlation_id,id FROM task_work_packages WHERE child_task_id=?', (tid,)).fetchone()
            version_number = int(c.execute(
                'SELECT COALESCE(MAX(version_number),0)+1 AS n FROM artifact_versions WHERE task_id=?', (tid,)
            ).fetchone()['n'])
            version_id = 'av_' + uuid.uuid4().hex[:24]
            scoped_submission = submission_manifest(c,task_technical_scope(c,tid), b.technical_acceptance, version_id)
            submitted_at = now()
            actor_type = 'AGENT' if a.get('actor_type') == 'AGENT' else 'MEMBER'
            actor_member_id = None if actor_type == 'AGENT' else a['id']
            agent_id = a.get('agent_id') if actor_type == 'AGENT' else None
            c.execute(
                'INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',
                (aid, tid, b.artifact_type, b.uri, b.commit_sha, json.dumps(b.metadata), submitted_at, tenant),
            )
            c.execute(
                'INSERT INTO artifact_versions(id,artifact_id,task_id,work_package_id,version_number,actor_type,actor_member_id,agent_id,tenant_id,review_status,created_at,quality_policy_snapshot) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (version_id, aid, tid, wp['id'] if wp else None, version_number, actor_type, actor_member_id,
                 agent_id, tenant, 'PENDING', submitted_at, json.dumps(quality_snapshot, sort_keys=True)),
            )
            if b.manual_rework_id:
                c.execute("""INSERT INTO artifact_manual_rework_deliveries
                    (rework_id,tenant_id,project_id,task_id,replacement_version_id,linked_at)
                    VALUES(?,?,?,?,?,?)""", (b.manual_rework_id, tenant, project_id, tid, version_id, submitted_at))
                event(c, 'artifact.manual_rework.resubmitted', a['id'], tid, {
                    'manual_rework_id': b.manual_rework_id, 'replacement_version_id': version_id,
                }, tenant_override=tenant)
            event(c, 'artifact.submitted', a['id'], tid, {
                'artifact_id': aid, 'artifact_version_id': version_id, 'version_number': version_number,
                'actor_type': actor_type, 'agent_id': agent_id, 'uri': b.uri,
                'work_package_id': wp['id'] if wp else None,
                'correlation_id': wp['correlation_id'] if wp else None,
                'workflow_run_id': latest_task_run_id(c, tenant, project_id, tid),
                **({'technical_acceptance': scoped_submission} if scoped_submission else {}),
            })
            quality_report = artifact_version_quality(c, version_id)
            quality_risks = record_project_quality_risks(c, version_id, quality_report, a['id'])
            regressions = ensure_task_regressions(
                c, tid, version_id, quality_report,
                requested_by_member_id=None if actor_type == 'AGENT' else a['id'],
            )
        return {
            'id': aid, 'task_id': tid, 'artifact_version_id': version_id,
            'version_number': version_number, 'review_status': 'PENDING',
            'quality': quality_report, 'quality_risks': quality_risks, 'regressions': regressions,
            'technical_acceptance': scoped_submission,
        }

    @app.post('/api/v1/tasks/{tid}/review')
    def review_task(tid:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization); decision=b.get('decision')
        if a.get('actor_type')=='AGENT': raise HTTPException(403,'Agent identities cannot review or approve work')
        if decision not in ('APPROVE','REJECT'): raise HTTPException(422,'decision must be APPROVE or REJECT')
        with conn() as c:
            begin_serialized_write(c)
            pid=task_project(c,tid)
            if not pid: raise HTTPException(404,'Task not found')
            authorization_source = task_review_authorization(c, pid, tid, a)
            if not authorization_source:
                raise HTTPException(403, 'Reviewer role required')
            if decision=='APPROVE':
                lock_technical_requirement(c, tid)
            task_sql='SELECT status FROM tasks WHERE id=?'
            if database_url.startswith(('postgresql://','postgres://')): task_sql += ' FOR UPDATE'
            task=c.execute(task_sql,(tid,)).fetchone()
            if task['status']!='REVIEW': raise HTTPException(409,'Task is not awaiting review')
            latest_version=c.execute('SELECT * FROM artifact_versions WHERE task_id=? ORDER BY version_number DESC LIMIT 1',(tid,)).fetchone()
            task_approval_quality=artifact_version_quality(c,latest_version['id']) if latest_version else None
            if decision=='APPROVE' and task_approval_quality and task_approval_quality['status']=='FAIL':
                raise HTTPException(409,detail={'message':'Artifact quality gate failed; task approval is blocked','artifact_version_id':latest_version['id'],'quality':task_approval_quality})
            if decision=='APPROVE':
                require_confirmed_technical_delivery(c, tid, latest_version['id'] if latest_version else None)
                enforce_required_artifact_types(c,tid,task_approval_quality if latest_version else None)
                enforce_task_quality_stage(c,tid,'DONE')
            if decision=='APPROVE':
                enforce_task_risk_resolution(c,tid)
                enforce_agent_execution_acceptance(c,pid,tid)
                workflow_stages=active_workflow_run_stages(c,pid,tid,task['status'])
                if workflow_stages is None: workflow_stages=project_workflow_config(c,pid).get('stages',[])
                enforce_workflow_transition(c,pid,task['status'],'DONE',workflow_stages)
                enforce_workflow_exit(c,pid,task['status'],a['id'],workflow_stages)
                enforce_workflow_stage(c,pid,'DONE',a['id'],tid,workflow_stages)
                packages=c.execute("SELECT w.child_task_id,t.status FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id WHERE w.parent_task_id=? AND w.status='ACTIVE'",(tid,)).fetchall()
                pending=[x['child_task_id'] for x in packages if x['status']!='DONE']
                missing=[x['child_task_id'] for x in packages if c.execute('SELECT 1 FROM artifacts WHERE task_id=? LIMIT 1',(x['child_task_id'],)).fetchone() is None]
                if pending or missing:
                    raise HTTPException(409,detail={'message':'Parent task cannot be approved until every active work package is approved and has at least one artifact','pending_work_packages':pending,'missing_artifacts':missing})
                if latest_version and latest_version['review_status']=='REJECTED':
                    raise HTTPException(409,'Latest artifact version was rejected; submit a new version before task approval')
            status='DONE' if decision=='APPROVE' else 'IN_PROGRESS'
            stamp=now()
            updated=c.execute('UPDATE tasks SET status=?,progress=?,updated_at=? WHERE id=? AND status=?',(status,100 if decision=='APPROVE' else 90,stamp,tid,'REVIEW'))
            if updated.rowcount != 1: raise HTTPException(409,'Task is no longer awaiting review')
            if decision=='APPROVE':
                _close_task_agent_grants(c,tid,'DONE',a['id'],stamp)
                record_human_task_completion(c,pid,tid,a['id'],stamp,str(b.get('comment',''))[:4000])
            else:
                record_task_review_rejection_stage(c,pid,tid,a['id'],stamp,str(b.get('comment',''))[:4000])
            version_status=latest_version['review_status'] if latest_version else None
            if latest_version and latest_version['review_status']=='PENDING':
                version_status='APPROVED' if decision=='APPROVE' else 'REJECTED'
                c.execute('UPDATE artifact_versions SET review_status=?,review_comment=?,reviewed_by_member_id=?,reviewed_at=? WHERE id=? AND review_status=\'PENDING\'',
                    (version_status,str(b.get('comment',''))[:4000],a['id'],stamp,latest_version['id']))
            if decision=='APPROVE':
                c.execute("UPDATE agent_task_assignments SET status='COMPLETED',updated_at=? WHERE task_id=? AND status='ACCEPTED'",(stamp,tid))
            sync_work_package_parent(c,tid,a['id'],'task_review_'+decision.lower())
            eid=event(c,'task.reviewed',a['id'],tid,{'decision':decision,'comment':b.get('comment',''),
                'artifact_version_id':latest_version['id'] if latest_version else None,
                'artifact_version_number':latest_version['version_number'] if latest_version else None,
                'artifact_review_status':version_status,'authorization_source':authorization_source})
            return {'task_id':tid,'status':status,'event_id':eid,'authorization_source':authorization_source,
                'artifact_version_id':latest_version['id'] if latest_version else None,
                'artifact_version_number':latest_version['version_number'] if latest_version else None,
                'artifact_review_status':version_status}

    @app.post('/api/v1/work-packages/{package_id}/review')
    def review_work_package(package_id:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT': raise HTTPException(403,'Agent identities cannot review or approve work packages')
        decision=str(b.get('decision','')).strip().upper()
        comment=str(b.get('comment',''))[:4000]
        if decision not in ('APPROVE','REJECT'): raise HTTPException(422,'decision must be APPROVE or REJECT')
        with conn() as c:
            begin_serialized_write(c)
            if decision=='APPROVE':
                child=c.execute('SELECT child_task_id FROM task_work_packages WHERE id=?',(package_id,)).fetchone()
                if child:
                    lock_technical_requirement(c, child['child_task_id'])
            package_sql='SELECT w.*,t.status AS task_status,t.progress FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id WHERE w.id=?'
            if database_url.startswith(('postgresql://','postgres://')): package_sql += ' FOR UPDATE'
            package=c.execute(package_sql,(package_id,)).fetchone()
            if not package: raise HTTPException(404,'Work package not found')
            pid=package['project_id']
            if is_admin(a): pass
            else:
                row=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',(pid,a['id'])).fetchone()
                if not row or row['role'] not in ('owner','manager','reviewer'): raise HTTPException(403,'Reviewer role required')
            if package['status']!='ACTIVE': raise HTTPException(409,'Work package is no longer active')
            if package['task_status']!='REVIEW': raise HTTPException(409,'Work package is not awaiting review')
            stamp=now()
            requested_version_id=str(b.get('artifact_version_id') or '').strip()
            latest_version=c.execute('SELECT * FROM artifact_versions WHERE task_id=? ORDER BY version_number DESC LIMIT 1',(package['child_task_id'],)).fetchone()
            work_package_quality=artifact_version_quality(c,latest_version['id']) if latest_version else None
            selected_version=latest_version
            if requested_version_id:
                selected_version=c.execute('SELECT * FROM artifact_versions WHERE id=? AND task_id=?',(requested_version_id,package['child_task_id'])).fetchone()
                if not selected_version: raise HTTPException(404,'Artifact version not found for this work package')
                if not latest_version or selected_version['id']!=latest_version['id']:
                    raise HTTPException(409,'Work package review must target the latest submitted artifact version')
            if decision=='APPROVE':
                require_confirmed_technical_delivery(c, package['child_task_id'], selected_version['id'] if selected_version else None)
                enforce_agent_execution_acceptance(c,pid,package['child_task_id'])
                workflow_stages=active_workflow_run_stages(c,pid,package['child_task_id'],package['task_status'])
                if workflow_stages is None: workflow_stages=project_workflow_config(c,pid).get('stages',[])
                enforce_workflow_transition(c,pid,package['task_status'],'DONE',workflow_stages)
                enforce_task_quality_stage(c,package['child_task_id'],'DONE')
                enforce_workflow_exit(c,pid,package['task_status'],a['id'],workflow_stages)
                enforce_workflow_stage(c,pid,'DONE',a['id'],package['child_task_id'],workflow_stages)
                if not selected_version:
                    raise HTTPException(409,'Work package must have an artifact version before approval')
                selected_quality=artifact_version_quality(c,selected_version['id'])
                if selected_quality and selected_quality['status']=='FAIL':
                    raise HTTPException(409,detail={'message':'Artifact quality gate failed; work package approval is blocked','artifact_version_id':selected_version['id'],'quality':selected_quality})
                enforce_required_artifact_types(c,package['child_task_id'],selected_quality)
                if selected_version['review_status']=='REJECTED':
                    raise HTTPException(409,'The selected artifact version was rejected; submit a new version')
                status='DONE'; progress=100
            else:
                status='IN_PROGRESS'; progress=90
            if selected_version and selected_version['review_status']=='PENDING':
                version_status='APPROVED' if decision=='APPROVE' else 'REJECTED'
                c.execute('UPDATE artifact_versions SET review_status=?,review_comment=?,reviewed_by_member_id=?,reviewed_at=? WHERE id=? AND review_status=\'PENDING\'',
                    (version_status,comment,a['id'],stamp,selected_version['id']))
            elif selected_version:
                version_status=selected_version['review_status']
            else:
                version_status=None
            updated=c.execute('UPDATE tasks SET status=?,progress=?,updated_at=? WHERE id=? AND status=?',(status,progress,stamp,package['child_task_id'],'REVIEW'))
            if updated.rowcount != 1: raise HTTPException(409,'Work package task is no longer awaiting review')
            if decision=='APPROVE':
                _close_task_agent_grants(c,package['child_task_id'],'DONE',a['id'],stamp)
                record_human_task_completion(c,pid,package['child_task_id'],a['id'],stamp,comment)
                c.execute("UPDATE agent_task_assignments SET status='COMPLETED',updated_at=? WHERE task_id=? AND status='ACCEPTED'",(stamp,package['child_task_id']))
            else:
                record_task_review_rejection_stage(c,pid,package['child_task_id'],a['id'],stamp,comment)
            sync_work_package_parent(c,package['child_task_id'],a['id'],'work_package_review_'+decision.lower())
            eid=event(c,'task.work_package.reviewed',a['id'],package['child_task_id'],{
                'work_package_id':package['id'],'parent_task_id':package['parent_task_id'],
                'artifact_version_id':selected_version['id'] if selected_version else None,
                'artifact_id':selected_version['artifact_id'] if selected_version else None,
                'artifact_version_number':selected_version['version_number'] if selected_version else None,
                'artifact_review_status':version_status,'decision':decision,'comment':comment})
            return {'work_package_id':package_id,'task_id':package['child_task_id'],'status':status,
                'progress':progress,'event_id':eid,'decision':decision,
                'artifact_version_id':selected_version['id'] if selected_version else None,
                'artifact_version_number':selected_version['version_number'] if selected_version else None}

    @app.get('/api/v1/tasks/{tid}/artifact-versions')
    def task_artifact_versions(tid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            if a.get('actor_type')=='AGENT':
                require_agent_task_grant(c,a,tid,'task.read')
            else:
                require_task_access(c,tid,a)
            rows=c.execute("""SELECT v.*,a.artifact_type,a.uri,a.commit_sha,a.metadata,
                m.name AS actor_name,rm.name AS reviewer_name
                FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
                LEFT JOIN members m ON m.id=v.actor_member_id
                LEFT JOIN members rm ON rm.id=v.reviewed_by_member_id
                WHERE v.task_id=? ORDER BY v.version_number DESC""",(tid,)).fetchall()
            result=[]
            technical_scope = task_technical_scope(c,tid)
            for raw in rows:
                item=dict(raw)
                try: item['metadata']=json.loads(item.get('metadata') or '{}')
                except Exception: item['metadata']={}
                technical_manifest = artifact_technical_manifest(c,technical_scope,item['id'])
                item['technical_acceptance'] = technical_manifest
                item['technical_acceptance_blockers'] = review_blockers(technical_scope,technical_manifest,item['id'])
                result.append(item)
            scope = c.execute("""SELECT p.id,p.tenant_id FROM tasks t
                JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id WHERE t.id=?""",
                (tid,)).fetchone()
            manual_reworks = list_manual_reworks(c, scope['tenant_id'], scope['id'], task_id=tid) if scope else []
            return {'items': result, 'total': len(result), 'manual_reworks': manual_reworks}

    @app.post('/api/v1/artifact-versions/{version_id}/review')
    def review_artifact_version(version_id:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT': raise HTTPException(403,'Agent cannot review or approve artifact versions')
        decision=str(b.get('decision','')).strip().upper()
        comment=b.get('comment','')
        comment=comment.strip()[:4000] if isinstance(comment,str) else ''
        if decision not in ('APPROVE','REJECT'): raise HTTPException(422,'decision must be APPROVE or REJECT')
        if decision=='REJECT' and not comment: raise HTTPException(422,'A rejection reason is required')
        with conn() as c:
            begin_serialized_write(c)
            version_task=c.execute('SELECT task_id FROM artifact_versions WHERE id=?',(version_id,)).fetchone()
            if not version_task: raise HTTPException(404,'Artifact version not found')
            if decision=='APPROVE':
                lock_technical_requirement(c, version_task['task_id'])
            task_lock_sql='SELECT id FROM tasks WHERE id=?'
            if database_url.startswith(('postgresql://','postgres://')): task_lock_sql += ' FOR UPDATE'
            c.execute(task_lock_sql,(version_task['task_id'],))
            version_sql="""SELECT v.*,a.uri,a.commit_sha,a.artifact_type,a.metadata FROM artifact_versions v
                JOIN artifacts a ON a.id=v.artifact_id WHERE v.id=?"""
            if database_url.startswith(('postgresql://','postgres://')): version_sql += ' FOR UPDATE'
            version=c.execute(version_sql,(version_id,)).fetchone()
            if not version: raise HTTPException(404,'Artifact version not found')
            pid=task_project(c,version['task_id'])
            if not pid: raise HTTPException(404,'Task not found')
            authorization_source = artifact_review_authorization(c, pid, version['task_id'], version['agent_id'], a)
            if not authorization_source:
                raise HTTPException(403,'Reviewer role required')
            if 'review_context' in b:
                require_project_access(c, pid, a)
                require_pinned_context(c, pid, a['tenant_id'], version['task_id'], version_id, b['review_context'])
            if version['review_status']!='PENDING': raise HTTPException(409,'Artifact version has already been reviewed')
            latest=c.execute('SELECT MAX(version_number) AS n FROM artifact_versions WHERE task_id=?',(version['task_id'],)).fetchone()['n']
            if decision=='APPROVE' and int(version['version_number'])!=int(latest):
                raise HTTPException(409,'Only the latest submitted artifact version can be approved')
            try: version_metadata=json.loads(version['metadata'] or '{}')
            except Exception: version_metadata={}
            version_quality=artifact_version_quality(c,version_id)
            if decision=='APPROVE' and version_quality['status']=='FAIL':
                raise HTTPException(409,detail={'message':'Artifact quality gate failed; version approval is blocked','artifact_version_id':version_id,'quality':version_quality})
            technical_scope = task_technical_scope(c,version['task_id'])
            technical = validate_technical_decision(
                technical_scope,artifact_technical_manifest(c,technical_scope,version_id),version_id,
                decision,comment,b.get('technical_acceptance'),
            )
            reviewed_at=now()
            status='APPROVED' if decision=='APPROVE' else 'REJECTED'
            updated=c.execute("UPDATE artifact_versions SET review_status=?,review_comment=?,reviewed_by_member_id=?,reviewed_at=? WHERE id=? AND review_status='PENDING'",
                (status,comment,a['id'],reviewed_at,version_id))
            if updated.rowcount!=1: raise HTTPException(409,'Artifact version review was already recorded')
            eid=event(c,'artifact.version.reviewed',a['id'],version['task_id'],{
                'artifact_version_id':version_id,'artifact_id':version['artifact_id'],
                'version_number':version['version_number'],'work_package_id':version['work_package_id'],
                'decision':decision,'comment':comment,'review_status':status,
                'workflow_run_id':latest_task_run_id(c, version['tenant_id'], pid, version['task_id']),
                'authorization_source':authorization_source,'technical_acceptance':technical})
            return {'artifact_version_id':version_id,'artifact_id':version['artifact_id'],
                'version_number':version['version_number'],'review_status':status,
                'reviewed_at':reviewed_at,'event_id':eid,'authorization_source':authorization_source,
                'technical_acceptance':technical}

    @app.get('/api/v1/tasks/{tid}/artifacts')
    def task_artifacts(tid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            if a.get('actor_type')=='AGENT':
                require_agent_task_grant(c,a,tid,'task.read')
            else:
                require_task_access(c,tid,a)
            return [dict(x) for x in c.execute('SELECT * FROM artifacts WHERE task_id=? ORDER BY created_at',(tid,))]

    return task_review_authorization
