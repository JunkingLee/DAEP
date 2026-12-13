"""Artifact quality policy validation and project policy read models."""

import json
import re

from fastapi import HTTPException

from app.core.quality.artifacts import DEFAULT_ARTIFACT_QUALITY_POLICY, QUALITY_POLICY_FIELDS


def validate_artifact_quality_policy(raw, allow_stage_overrides=True):
    if not isinstance(raw, dict):
        raise HTTPException(422, 'Artifact quality policy must be an object')
    allowed = QUALITY_POLICY_FIELDS | ({'stage_overrides'} if allow_stage_overrides else set())
    unknown = set(raw) - allowed
    if unknown:
        raise HTTPException(422, detail={'message':'Unknown artifact quality policy fields','fields':sorted(unknown)})
    policy = dict(DEFAULT_ARTIFACT_QUALITY_POLICY)
    for key in QUALITY_POLICY_FIELDS:
        if key in raw:
            policy[key] = raw[key]
    coverage = policy['min_coverage_percent']
    if coverage is not None and (isinstance(coverage,bool) or not isinstance(coverage,(int,float)) or not 0 <= coverage <= 100):
        raise HTTPException(422,'min_coverage_percent must be null or a number from 0 to 100')
    failed = policy['max_failed_tests']
    if failed is not None and (isinstance(failed,bool) or not isinstance(failed,int) or failed < 0):
        raise HTTPException(422,'max_failed_tests must be null or a non-negative integer')
    if not isinstance(policy['require_test_report'],bool) or not isinstance(policy['require_regression_after_failure'],bool):
        raise HTTPException(422,'require_test_report and require_regression_after_failure must be booleans')
    required = policy['required_artifact_types']
    if not isinstance(required,list) or len(required)>32 or any(not isinstance(x,str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}',x.strip().lower().replace('-','_')) for x in required):
        raise HTTPException(422,'required_artifact_types must contain up to 32 valid artifact type names')
    policy['required_artifact_types'] = list(dict.fromkeys(x.strip().lower().replace('-','_') for x in required))
    for key in ('require_commit_sha','require_test_report','require_regression_after_failure'):
        if not isinstance(policy[key],bool):
            raise HTTPException(422,f'{key} must be a boolean')
    overrides = raw.get('stage_overrides', {})
    if not isinstance(overrides,dict) or len(overrides)>20:
        raise HTTPException(422,'stage_overrides must be an object with at most 20 stages')
    clean_overrides = {}
    for stage, override in overrides.items():
        stage_key = str(stage).strip().upper()
        if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,39}',stage_key):
            raise HTTPException(422,'Invalid workflow stage key in stage_overrides')
        validated_override=validate_artifact_quality_policy(override,allow_stage_overrides=False)
        clean_overrides[stage_key] = {k:validated_override[k] for k in QUALITY_POLICY_FIELDS if k in override}
    policy['stage_overrides'] = clean_overrides
    return policy

def project_artifact_quality_policy(c, project_id):
    row=c.execute("SELECT config,updated_by,updated_at FROM project_gates WHERE project_id=? AND gate_key='ARTIFACT_QUALITY'",(project_id,)).fetchone()
    if not row:
        return {'policy':dict(DEFAULT_ARTIFACT_QUALITY_POLICY),'updated_by':None,'updated_at':None,'source':'system-default'}
    try: raw=json.loads(row['config'] or '{}')
    except Exception: raw={}
    return {'policy':validate_artifact_quality_policy(raw),'updated_by':row['updated_by'],'updated_at':row['updated_at'],'source':'project'}

def effective_artifact_quality_policy(record, stage):
    base=dict(record.get('policy') or DEFAULT_ARTIFACT_QUALITY_POLICY)
    overrides=base.pop('stage_overrides',{}) or {}
    override=overrides.get(str(stage or '').upper(),{})
    base.update({k:v for k,v in override.items() if k in QUALITY_POLICY_FIELDS})
    return base

def artifact_quality_policy_snapshot(c, project_id, stage):
    record=project_artifact_quality_policy(c,project_id)
    return {'policy':effective_artifact_quality_policy(record,stage),
            'project_policy':record.get('policy') or dict(DEFAULT_ARTIFACT_QUALITY_POLICY),
            'stage':str(stage or '').upper(),
            'policy_updated_at':record.get('updated_at'),'policy_source':record.get('source')}
