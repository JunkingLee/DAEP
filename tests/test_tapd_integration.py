"""Tests for the TAPD Open API adapter."""
import json
import urllib.parse

from app.integrations.tapd.client import TapdClient, TapdConfig


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()
    def read(self):
        return self.payload


def test_create_feedback_bug_searches_marker_before_create():
    calls = []
    marker = "[DAEP-FEEDBACK:feedback-1]"

    def opener(request, timeout):
        calls.append((request.method, request.full_url, request.data))
        if request.method == "GET":
            return FakeResponse({"status": 1, "data": []})
        return FakeResponse({"status": 1, "data": {"Bug": {"id": "tapd-1"}}})

    client = TapdClient(TapdConfig("user", "password", "123"), opener=opener)
    bug_id = client.create_feedback_bug({
        "id": "feedback-1", "requirement_id": "req-1", "task_id": "task-1",
        "workflow_run_id": "run-1", "execution_id": "exec-1",
        "feedback_stage_key": "TEST", "root_cause_note": "root cause",
        "corrective_action": "fix", "requirement_title": "Requirement A",
    })
    assert bug_id == "tapd-1"
    assert [method for method, _, _ in calls] == ["GET", "POST"]
    params = urllib.parse.parse_qs(calls[1][2].decode())
    assert params["workspace_id"] == ["123"]
    assert marker in params["description"][0]
    assert "exec-1" in params["description"][0]


def test_create_feedback_bug_returns_existing_marker_without_duplicate():
    marker = "[DAEP-FEEDBACK:feedback-2]"
    calls = []

    def opener(request, timeout):
        calls.append(request.method)
        return FakeResponse({
            "status": 1,
            "data": [{"Bug": {"id": "existing-2", "description": "details " + marker}}],
        })

    client = TapdClient(TapdConfig("user", "password", "123"), opener=opener)
    bug_id = client.create_feedback_bug({"id": "feedback-2"})
    assert bug_id == "existing-2"
    assert calls == ["GET"]
