"""Task artifact quality, regression gates, and project risk services."""
import json
import uuid
from fastapi import HTTPException

from app.core.service_types import QualityServices


def build_task_quality_services(*, task_project, project_artifact_quality_policy, DEFAULT_ARTIFACT_QUALITY_POLICY, assess_artifact_quality, effective_artifact_quality_policy, now, event) -> QualityServices:
    """Bind database/runtime dependencies without importing app.main."""
    def enforce_required_artifact_types(c, task_id, quality_report=None):
        if isinstance(quality_report,dict):
            snapshot=quality_report.get('policy_snapshot')
            policy=(snapshot.get('policy') or {}) if isinstance(snapshot,dict) else dict(DEFAULT_ARTIFACT_QUALITY_POLICY)
        else:
            project_id=task_project(c,task_id)
            policy=project_artifact_quality_policy(c,project_id)['policy'] if project_id else {}
        required=list(policy.get('required_artifact_types') or [])
        if policy.get('require_test_report'):
            required.append('test_report')
        required=list(dict.fromkeys(str(x).lower().replace('-','_') for x in required))
        if not required:
            return
        missing=[]; rejected=[]; failed=[]
        for artifact_type in required:
            row=c.execute("""SELECT v.id,v.review_status FROM artifact_versions v
                JOIN artifacts a ON a.id=v.artifact_id
                WHERE v.task_id=? AND lower(replace(a.artifact_type,'-','_'))=?
                ORDER BY v.version_number DESC LIMIT 1""",(task_id,artifact_type)).fetchone()
            if not row:
                missing.append(artifact_type)
                continue
            if row['review_status']=='REJECTED':
                rejected.append(artifact_type)
                continue
            report=artifact_version_quality(c,row['id'])
            if report and report.get('status')=='FAIL':
                failed.append({'artifact_type':artifact_type,'artifact_version_id':row['id'],'quality':report})
        if missing or rejected or failed:
            raise HTTPException(409,detail={'message':'Required artifact types are missing or failed quality checks; approval is blocked',
                'task_id':task_id,'missing_artifact_types':missing,'rejected_artifact_types':rejected,
                'failed_required_artifacts':failed})

    def evaluate_task_quality_for_stage(c, task_id, stage):
        project_id=task_project(c,task_id)
        if not project_id:
            raise HTTPException(404,'Task not found')
        current_record=project_artifact_quality_policy(c,project_id)
        rows=c.execute("""SELECT v.id AS version_id,v.version_number,v.review_status,v.quality_policy_snapshot,
            a.artifact_type,a.uri,a.commit_sha,a.metadata
            FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
            WHERE v.task_id=? AND v.version_number=(
                SELECT MAX(v2.version_number) FROM artifact_versions v2
                JOIN artifacts a2 ON a2.id=v2.artifact_id
                WHERE v2.task_id=v.task_id AND lower(replace(a2.artifact_type,'-','_'))=lower(replace(a.artifact_type,'-','_')))
            ORDER BY v.version_number DESC""",(task_id,)).fetchall()
        # The newest submitted evidence establishes the immutable project-policy
        # snapshot governing this task's subsequent stage checks.
        governing_policy=None
        if rows:
            try:
                newest_snapshot=json.loads(rows[0]['quality_policy_snapshot'] or '')
                if isinstance(newest_snapshot,dict):
                    governing_policy=newest_snapshot.get('project_policy') or newest_snapshot.get('policy')
            except Exception:
                governing_policy=None
        if not isinstance(governing_policy,dict):
            governing_policy=current_record.get('policy') or dict(DEFAULT_ARTIFACT_QUALITY_POLICY)
        record={'policy':governing_policy}
        policy=effective_artifact_quality_policy(record,stage)
        required=list(policy.get('required_artifact_types') or [])
        if policy.get('require_test_report'):
            required.append('test_report')
        required=list(dict.fromkeys(str(x).lower().replace('-','_') for x in required))
        reports=[]; found=set()
        for raw in rows:
            item=dict(raw); kind=str(item['artifact_type'] or '').lower().replace('-','_'); found.add(kind)
            try: metadata=json.loads(item.get('metadata') or '{}')
            except Exception: metadata={}
            report=assess_artifact_quality(item['artifact_type'],item['uri'],item['commit_sha'],metadata,policy=policy)
            reports.append({'artifact_version_id':item['version_id'],'artifact_type':kind,
                'version_number':item['version_number'],'review_status':item['review_status'],'quality':report})
        missing=[x for x in required if x not in found]
        rejected=[x['artifact_type'] for x in reports if x['review_status']=='REJECTED' and x['artifact_type'] in required]
        failed=[{'artifact_type':x['artifact_type'],'artifact_version_id':x['artifact_version_id'],'quality':x['quality']}
            for x in reports if x['quality']['status']=='FAIL']
        policy_enforced=bool(required or policy.get('min_coverage_percent') is not None
            or policy.get('max_failed_tests') is not None or policy.get('require_commit_sha'))
        failed_required=failed if policy_enforced else []
        blocked=bool(missing or rejected or failed_required)
        return {'task_id':task_id,'stage':str(stage or '').upper(),'policy':policy,
            'policy_snapshot_source':'latest-artifact-submission' if rows else current_record.get('source'),
            'artifact_count':len(reports),'missing_artifact_types':missing,
            'rejected_artifact_types':rejected,'failed_artifacts':failed,
            'failed_required_artifacts':failed_required,'blocked':blocked,'artifacts':reports}

    def regression_quality_gate(c, task_id, stage, policy):
        """Require first-class regression cases after historical quality failures."""
        if str(stage or '').upper()!='REVIEW' or not policy.get('require_regression_after_failure',True):
            return {'required':False,'blocked':False,'failed_artifact_versions':[],'regression_artifact_version_id':None}
        rows=c.execute("""SELECT v.id,v.version_number,v.created_at,v.review_status,a.artifact_type,a.uri,a.commit_sha,a.metadata
            FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
            WHERE v.task_id=? ORDER BY v.version_number ASC""",(task_id,)).fetchall()
        failures=[]; latest_failure_version=0
        for row in rows:
            try: metadata=json.loads(row['metadata'] or '{}')
            except Exception: metadata={}
            report=assess_artifact_quality(row['artifact_type'],row['uri'],row['commit_sha'],metadata,policy=policy)
            if report.get('status')=='FAIL':
                failures.append({'artifact_version_id':row['id'],'version_number':row['version_number'],'artifact_type':row['artifact_type']})
                latest_failure_version=max(latest_failure_version,int(row['version_number'] or 0))
                ensure_task_regressions(c,task_id,row['id'],report)
        gate=evaluate_task_regression_gate(c,task_id)
        if gate['required']:
            passed=[x for x in gate['items'] if x.get('gate_passed')]
            return {'required':True,'blocked':gate['blocked'],'failed_artifact_versions':failures,
                'regression_artifact_version_id':passed[-1]['evidence_artifact_version_id'] if passed else None,
                'regression_cases':gate['items'],'message':gate['message']}
        # Legacy databases may have failures created before regression cases existed.
        regression_candidates=[]
        for row in rows:
            kind=str(row['artifact_type'] or '').lower().replace('-','_')
            if kind not in ('regression_test_report','regression_report') or int(row['version_number'] or 0)<=latest_failure_version:
                continue
            try: metadata=json.loads(row['metadata'] or '{}')
            except Exception: metadata={}
            report=assess_artifact_quality(row['artifact_type'],row['uri'],row['commit_sha'],metadata,policy=policy)
            if row['review_status']!='REJECTED' and report.get('status')=='PASS':
                regression_candidates.append(row)
        passed=regression_candidates[-1] if regression_candidates else None
        return {'required':bool(failures),'blocked':bool(failures) and passed is None,
            'failed_artifact_versions':failures,'regression_artifact_version_id':passed['id'] if passed else None,
            'message':'A passing regression_test_report newer than the latest failed quality artifact is required before REVIEW' if failures and passed is None else None}

    def ensure_task_regressions(c, task_id, failed_version_id, report, requested_by_member_id=None):
        """Materialize quality failures as first-class regression cases."""
        if not report or report.get('status') != 'FAIL':
            return []
        version=c.execute("""SELECT v.id,v.tenant_id,v.task_id,t.title,r.project_id
            FROM artifact_versions v JOIN tasks t ON t.id=v.task_id
            JOIN requirements r ON r.id=t.requirement_id WHERE v.id=?""",(failed_version_id,)).fetchone()
        if not version:
            return []
        created=[]
        for check in report.get('checks') or []:
            if not isinstance(check,dict) or check.get('status')!='FAIL':
                continue
            check_key=str(check.get('key') or 'quality_failure').strip().lower() or 'quality_failure'
            risk=c.execute("""SELECT id FROM project_risk_events
                WHERE project_id=? AND task_id=? AND artifact_version_id=? AND quality_check_key=?
                ORDER BY created_at DESC LIMIT 1""",
                (version['project_id'],task_id,failed_version_id,check_key)).fetchone()
            existing=c.execute("""SELECT * FROM task_regressions
                WHERE failed_artifact_version_id=? AND quality_check_key=?""",
                (failed_version_id,check_key)).fetchone()
            if existing:
                created.append(dict(existing))
                continue
            rid='reg_'+uuid.uuid4().hex[:24]
            stamp=now()
            c.execute("""INSERT INTO task_regressions(
                id,tenant_id,project_id,task_id,failed_artifact_version_id,risk_id,quality_check_key,
                status,requested_by_member_id,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (rid,version['tenant_id'],version['project_id'],task_id,failed_version_id,
                 risk['id'] if risk else None,check_key,'REQUIRED',requested_by_member_id,stamp,stamp))
            event(c,'task.regression.required',requested_by_member_id,task_id,{
                'regression_id':rid,'failed_artifact_version_id':failed_version_id,
                'risk_id':risk['id'] if risk else None,'quality_check_key':check_key
            },tenant_override=version['tenant_id'])
            created.append({'id':rid,'status':'REQUIRED','failed_artifact_version_id':failed_version_id,
                            'risk_id':risk['id'] if risk else None,'quality_check_key':check_key})
        return created

    def evaluate_task_regression_gate(c, task_id):
        """A failed quality check requires a later passing regression evidence artifact."""
        rows=c.execute("""SELECT r.*,fv.version_number AS failed_version_number,
                ev.version_number AS evidence_version_number
            FROM task_regressions r
            JOIN artifact_versions fv ON fv.id=r.failed_artifact_version_id
            LEFT JOIN artifact_versions ev ON ev.id=r.evidence_artifact_version_id
            WHERE r.task_id=? ORDER BY r.created_at""",(task_id,)).fetchall()
        if not rows:
            return {'required':False,'blocked':False,'items':[]}
        items=[]; blocked=False
        for row in rows:
            item=dict(row)
            valid=(row['status']=='PASSED'
                   and row['evidence_artifact_version_id'] is not None
                   and int(row['evidence_version_number'] or 0)>int(row['failed_version_number'] or 0))
            item['gate_passed']=valid
            items.append(item)
            if row['status']!='CANCELLED' and not valid:
                blocked=True
        return {'required':True,'blocked':blocked,'items':items,
                'message':'All required regression cases must have a later passing regression evidence artifact before REVIEW' if blocked else None}

    def enforce_task_risk_resolution(c, task_id):
        """Acceptance gate: every quality risk generated for this task must be resolved or dismissed."""
        rows=c.execute("""SELECT id,status,severity,title,quality_check_key,artifact_version_id
            FROM project_risk_events WHERE task_id=? ORDER BY CASE status WHEN 'OPEN' THEN 0
            WHEN 'IN_PROGRESS' THEN 1 ELSE 2 END,severity DESC,last_seen_at DESC""",(task_id,)).fetchall()
        blockers=[dict(x) for x in rows if x['status'] not in ('RESOLVED','DISMISSED')]
        if blockers:
            raise HTTPException(409,detail={
                'message':'Task cannot reach DONE/acceptance while quality risks remain open',
                'task_id':task_id,'open_risks':blockers
            })
        return {'blocked':False,'risk_count':len(rows),'open_risks':[]}

    def enforce_task_quality_stage(c, task_id, stage):
        result=evaluate_task_quality_for_stage(c,task_id,stage)
        # Stage rules first report the concrete required-evidence/quality failure.
        # Regression is evaluated only after the base artifact gate passes, so callers
        # receive the actionable quality blocker before the follow-up regression gate.
        if result['blocked']:
            raise HTTPException(409,detail={'message':'Project artifact quality gate blocks workflow stage transition',
                'task_id':task_id,'target_stage':result['stage'],'missing_artifact_types':result['missing_artifact_types'],
                'rejected_artifact_types':result['rejected_artifact_types'],
                'failed_required_artifacts':result['failed_required_artifacts'],'policy':result['policy']})
        regression=regression_quality_gate(c,task_id,stage,result['policy'])
        result['regression_gate']=regression
        if regression['blocked']:
            raise HTTPException(409,detail={'message':regression['message'],'task_id':task_id,
                'failed_artifact_versions':regression['failed_artifact_versions'],'required_artifact_type':'regression_test_report'})
        return result

    def artifact_version_quality(c, version_id):
        row=c.execute("""SELECT v.id AS artifact_version_id,v.version_number,v.review_status,v.quality_policy_snapshot,
            a.artifact_type,a.uri,a.commit_sha,a.metadata
            FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id WHERE v.id=?""",(version_id,)).fetchone()
        if not row: return None
        item=dict(row)
        try: metadata=json.loads(item.get('metadata') or '{}')
        except Exception: metadata={}
        try: snapshot=json.loads(item.get('quality_policy_snapshot') or '')
        except Exception: snapshot=None
        report=assess_artifact_quality(item.get('artifact_type'),item.get('uri'),item.get('commit_sha'),metadata,
            policy=(snapshot.get('policy') if isinstance(snapshot,dict) else None))
        if isinstance(snapshot,dict): report['policy_snapshot']=snapshot
        return report

    def record_project_quality_risks(c, version_id, report, actor_id=None):
        """Persist one risk per task/artifact/check and append immutable failure occurrences."""
        if not report or report.get('status') != 'FAIL':
            return []
        version = c.execute("""SELECT v.id AS version_id,v.task_id,v.tenant_id,v.actor_type,
            v.actor_member_id,v.agent_id,a.artifact_type,t.title AS task_title,
            r.project_id,p.name AS project_name
            FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
            JOIN tasks t ON t.id=v.task_id JOIN requirements r ON r.id=t.requirement_id
            JOIN projects p ON p.id=r.project_id WHERE v.id=?""",(version_id,)).fetchone()
        if not version:
            return []
        item=dict(version)
        artifact_type=str(item.get('artifact_type') or 'unknown').strip().lower().replace('-','_')
        stamp=now()
        recorded=[]
        for check in report.get('checks') or []:
            if not isinstance(check,dict) or check.get('status') != 'FAIL':
                continue
            check_key=str(check.get('key') or 'quality_failure').strip().lower() or 'quality_failure'
            risk_key=':'.join((str(item['task_id']),artifact_type,check_key))
            existing=c.execute("""SELECT * FROM project_risk_events
                WHERE tenant_id=? AND project_id=? AND risk_key=?""",
                (item['tenant_id'],item['project_id'],risk_key)).fetchone()
            if existing:
                risk_id=existing['id']
                duplicate=c.execute("""SELECT id FROM project_risk_occurrences
                    WHERE risk_id=? AND artifact_version_id=? AND quality_check_key=?""",
                    (risk_id,version_id,check_key)).fetchone()
                if duplicate:
                    continue
                count=int(existing['occurrence_count'])+1
                severity='LOW' if count==1 else ('MEDIUM' if count==2 else 'HIGH')
                previous_status=existing['status']
                status='OPEN' if previous_status in ('RESOLVED','DISMISSED') else previous_status
                c.execute("""UPDATE project_risk_events SET artifact_version_id=?,description=?,
                    occurrence_count=?,severity=?,status=?,last_seen_at=?,resolved_at=CASE
                    WHEN ?='OPEN' THEN NULL ELSE resolved_at END,updated_at=?,
                    source_actor_type=?,source_member_id=?,source_agent_id=? WHERE id=?""",
                    (version_id,str(check.get('message') or '质量检查失败'),count,severity,status,stamp,
                     status,stamp,item['actor_type'],item['actor_member_id'],item['agent_id'],risk_id))
                event_type='project.quality_risk.reopened' if status=='OPEN' and previous_status in ('RESOLVED','DISMISSED') else 'project.quality_risk.occurrence_recorded'
            else:
                risk_id='risk_'+uuid.uuid4().hex[:24]
                count=1
                severity='LOW'
                status='OPEN'
                title='质量检查失败：'+str(item.get('artifact_type') or '交付物')+' / '+check_key
                c.execute("""INSERT INTO project_risk_events(
                    id,tenant_id,project_id,task_id,artifact_version_id,risk_key,artifact_type,
                    quality_check_key,title,description,severity,status,occurrence_count,
                    first_seen_at,last_seen_at,source_actor_type,source_member_id,source_agent_id,
                    created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (risk_id,item['tenant_id'],item['project_id'],item['task_id'],version_id,risk_key,
                 artifact_type,check_key,title,str(check.get('message') or '质量检查失败'),
                 severity,status,count,stamp,stamp,item['actor_type'],item['actor_member_id'],
                 item['agent_id'],stamp,stamp))
                event_type='project.quality_risk.created'
            occurrence_id='rko_'+uuid.uuid4().hex[:24]
            c.execute("""INSERT INTO project_risk_occurrences(
                id,tenant_id,project_id,task_id,risk_id,artifact_version_id,quality_check_key,
                severity,message,actor_type,actor_member_id,agent_id,occurred_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (occurrence_id,item['tenant_id'],item['project_id'],item['task_id'],risk_id,
             version_id,check_key,severity,str(check.get('message') or '质量检查失败'),
             item['actor_type'],item['actor_member_id'],item['agent_id'],stamp))
            audit_id=event(c,event_type,actor_id or item['actor_member_id'],item['task_id'],{
                'project_id':item['project_id'],'risk_id':risk_id,'risk_key':risk_key,
                'artifact_version_id':version_id,'quality_check_key':check_key,
                'severity':severity,'status':status,'occurrence_count':count,
                'artifact_type':item.get('artifact_type')
            })
            recorded.append({'risk_id':risk_id,'occurrence_id':occurrence_id,
                             'severity':severity,'status':status,'occurrence_count':count,
                             'audit_event_id':audit_id})
        return recorded
    return {
        "enforce_required_artifact_types": enforce_required_artifact_types,
        "evaluate_task_quality_for_stage": evaluate_task_quality_for_stage,
        "regression_quality_gate": regression_quality_gate,
        "ensure_task_regressions": ensure_task_regressions,
        "evaluate_task_regression_gate": evaluate_task_regression_gate,
        "enforce_task_risk_resolution": enforce_task_risk_resolution,
        "enforce_task_quality_stage": enforce_task_quality_stage,
        "artifact_version_quality": artifact_version_quality,
        "record_project_quality_risks": record_project_quality_risks,
    }
