"""Task regression query and result APIs."""
from __future__ import annotations

import json
from fastapi import Header, HTTPException


def register_task_regression_routes(
    app, conn, actor, require_agent_task_grant, require_task_access,
    begin_serialized_write, DATABASE_URL, now, assess_artifact_quality,
    artifact_quality_policy_snapshot, task_project, event,
):
    @app.get('/api/v1/tasks/{tid}/regressions')
    def task_regressions(tid: str, authorization: str = Header(None)):
        a = actor(authorization)
        with conn() as c:
            if a.get('actor_type') == 'AGENT':
                require_agent_task_grant(c, a, tid, 'task.read')
            else:
                require_task_access(c, tid, a)
            rows = c.execute("""SELECT r.*,fv.version_number AS failed_version_number,
                ev.version_number AS evidence_version_number,ev.review_status AS evidence_review_status,
                ea.artifact_type AS evidence_artifact_type
                FROM task_regressions r
                JOIN artifact_versions fv ON fv.id=r.failed_artifact_version_id
                LEFT JOIN artifact_versions ev ON ev.id=r.evidence_artifact_version_id
                LEFT JOIN artifacts ea ON ea.id=ev.artifact_id
                WHERE r.task_id=? ORDER BY r.created_at DESC""", (tid,)).fetchall()
            return {'task_id': tid, 'items': [dict(x) for x in rows]}

    @app.post('/api/v1/tasks/{tid}/regressions/{regression_id}/result')
    def record_regression_result(
        tid: str, regression_id: str, b: dict, authorization: str = Header(None)
    ):
        a = actor(authorization)
        if a.get('actor_type') == 'AGENT':
            raise HTTPException(403, 'Agent cannot mark regression results')
        status = str(b.get('status', '')).strip().upper()
        if status not in ('RUNNING', 'PASSED', 'FAILED'):
            raise HTTPException(422, 'status must be RUNNING, PASSED, or FAILED')
        summary = str(b.get('result_summary', '')).strip()
        if len(summary) > 4000:
            raise HTTPException(422, 'result_summary must be <= 4000 characters')
        with conn() as c:
            begin_serialized_write(c)
            require_task_access(c, tid, a)
            sql = """SELECT r.*,fv.version_number AS failed_version_number
                FROM task_regressions r JOIN artifact_versions fv ON fv.id=r.failed_artifact_version_id
                WHERE r.id=? AND r.task_id=?"""
            if DATABASE_URL.startswith(('postgresql://', 'postgres://')):
                sql += ' FOR UPDATE'
            row = c.execute(sql, (regression_id, tid)).fetchone()
            if not row:
                raise HTTPException(404, 'Regression case not found')
            if row['status'] == 'CANCELLED':
                raise HTTPException(409, 'Regression case is cancelled')
            evidence_id = str(b.get('evidence_artifact_version_id') or '').strip() or None
            fix_commit_sha = str(b.get('fix_commit_sha') or '').strip() or None
            if status == 'PASSED':
                if not fix_commit_sha:
                    raise HTTPException(422, 'fix_commit_sha is required when passing regression')
                if not evidence_id:
                    raise HTTPException(422, 'evidence_artifact_version_id is required when passing regression')
                evidence = c.execute("""SELECT v.*,a.artifact_type,a.uri,a.commit_sha,a.metadata
                    FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
                    WHERE v.id=? AND v.task_id=?""", (evidence_id, tid)).fetchone()
                if not evidence:
                    raise HTTPException(404, 'Regression evidence artifact version not found')
                if int(evidence['version_number']) <= int(row['failed_version_number']):
                    raise HTTPException(409, 'Regression evidence must be newer than the failed artifact version')
                kind = str(evidence['artifact_type'] or '').lower().replace('-', '_')
                if kind not in ('regression_test_report', 'regression_report'):
                    raise HTTPException(422, 'Regression evidence must use regression_test_report or regression_report')
                try:
                    metadata = json.loads(evidence['metadata'] or '{}')
                except Exception:
                    metadata = {}
                report = assess_artifact_quality(
                    evidence['artifact_type'], evidence['uri'], evidence['commit_sha'], metadata,
                    policy=artifact_quality_policy_snapshot(c, task_project(c, tid), 'REVIEW').get('policy'),
                )
                if evidence['review_status'] == 'REJECTED' or report.get('status') != 'PASS':
                    raise HTTPException(409, 'Regression evidence artifact must pass quality checks and not be rejected')
            stamp = now()
            completed = stamp if status in ('PASSED', 'FAILED') else None
            c.execute("""UPDATE task_regressions SET status=?,fix_commit_sha=?,evidence_artifact_version_id=?,
                result_summary=?,executed_by_member_id=?,updated_at=?,completed_at=? WHERE id=?""",
                (status, fix_commit_sha, evidence_id, summary, a['id'], stamp, completed, regression_id))
            event(c, 'task.regression.resulted', a['id'], tid, {
                'regression_id': regression_id, 'status': status, 'fix_commit_sha': fix_commit_sha,
                'evidence_artifact_version_id': evidence_id, 'result_summary': summary
            })
            updated = c.execute('SELECT * FROM task_regressions WHERE id=?', (regression_id,)).fetchone()
            return {'regression': dict(updated)}
