"""Isolated technical-evidence fixtures for existing end-to-end contracts."""

from tests.api_support import ADMIN, client


def scope_technical_task(task_id, *, headers=ADMIN, ids=None, reason="Task owns these delivery outcomes"):
    path = f"/api/v1/tasks/{task_id}"
    scope = client.get(path, headers=headers).json()["technical_acceptance"]
    selected = [row["id"] for row in scope["criteria"]] if ids is None else ids
    result = client.put(path + "/technical-acceptance-scope", headers=headers, json={
        "baseline_sha256": scope["baseline_sha256"], "criterion_ids": selected, "reason": reason,
    })
    assert result.status_code == 200, result.text
    return result.json()


def technical_proof(scope, reference="https://example.invalid/isolated-ci-evidence", digest="a" * 64):
    return {"scope_sha256": scope["scope_sha256"], "run_id": scope["run_id"], "checks": [
        {"criterion_id": row["id"], "outcome": "PASS", "note": "Synthetic fixture for the exercised business flow",
         "evidence": [{"reference": reference, "sha256": digest}]}
        for row in scope["criteria"] if row["applicable"]
    ]}


def technical_approve(version_id, scope, *, headers=ADMIN):
    result = client.post(f"/api/v1/artifact-versions/{version_id}/review", headers=headers, json={
        "decision": "APPROVE", "comment": "Technical evidence verified for this isolated fixture",
        "technical_acceptance": {"scope_sha256": scope["scope_sha256"],
                                 "confirmed_criterion_ids": [row["id"] for row in scope["criteria"] if row["applicable"]]},
    })
    assert result.status_code == 200, result.text
    return result.json()
