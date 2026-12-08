import json
from io import BytesIO

from daep_worker import worker


class FakeResponse:
    status = 202
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return b'{}'


def test_deliver_requires_independent_broker_credential(monkeypatch):
    monkeypatch.setattr(worker, "DEST", "https://broker.example/events")
    monkeypatch.setattr(worker, "BROKER_TOKEN", "")
    item = {"id": "obx-1", "event_type": "message.created", "attempts": 1, "payload": {"message_id": "msg-1"}}
    try:
        worker.deliver(item)
    except RuntimeError as exc:
        assert "DAEP_BROKER_WEBHOOK_TOKEN" in str(exc)
    else:
        raise AssertionError("missing broker token must fail closed")


def test_deliver_sends_auth_and_stable_idempotency_headers(monkeypatch):
    captured = {}
    def fake_urlopen(req, timeout):
        captured["headers"] = dict(req.header_items())
        captured["body"] = json.loads(req.data.decode())
        captured["timeout"] = timeout
        return FakeResponse()
    monkeypatch.setattr(worker, "DEST", "https://broker.example/events")
    monkeypatch.setattr(worker, "BROKER_TOKEN", "broker-secret-" + "x" * 40)
    monkeypatch.setattr(worker.urllib.request, "urlopen", fake_urlopen)
    item = {"id": "obx-stable-123", "event_type": "message.created", "attempts": 3, "payload": {"message_id": "msg-1", "content": "hello"}}
    worker.deliver(item)
    headers = {k.lower(): v for k, v in captured["headers"].items()}
    assert headers["authorization"] == "Bearer " + worker.BROKER_TOKEN
    assert headers["x-daep-outbox-id"] == "obx-stable-123"
    assert headers["x-daep-delivery-attempt"] == "3"
    assert headers["x-daep-message-id"] == "msg-1"
    assert captured["body"] == item["payload"]


def test_run_once_dispatches_grant_reminders_without_blocking_outbox(monkeypatch):
    calls = []
    def fake_call(method, path, payload=None):
        calls.append((method, path, payload))
        if path == "/internal/v1/outbox/claim":
            return {"items": [], "count": 0}
        if path == "/internal/v1/collaboration-grants/reminders/dispatch":
            return {"dispatched": 2, "checked": 3}
        if path == "/internal/v1/workflow-agent-executions/interventions/reminders/dispatch":
            return {"dispatched": 1, "examined": 2}
        raise AssertionError(path)
    monkeypatch.setattr(worker, "call", fake_call)
    assert worker.run_once() == 0
    assert [path for _, path, _ in calls] == [
        "/internal/v1/outbox/claim",
        "/internal/v1/collaboration-grants/reminders/dispatch",
        "/internal/v1/workflow-agent-executions/interventions/reminders/dispatch",
    ]


def test_run_once_keeps_outbox_working_when_reminder_dispatch_fails(monkeypatch):
    calls = []
    def fake_call(method, path, payload=None):
        calls.append(path)
        if path == "/internal/v1/outbox/claim":
            return {"items": [], "count": 0}
        raise RuntimeError("reminder endpoint unavailable")
    monkeypatch.setattr(worker, "call", fake_call)
    assert worker.run_once() == 0
    assert calls == [
        "/internal/v1/outbox/claim",
        "/internal/v1/collaboration-grants/reminders/dispatch",
        "/internal/v1/workflow-agent-executions/interventions/reminders/dispatch",
    ]


def test_agent_runtime_requires_https_or_localhost(monkeypatch):
    monkeypatch.setattr(worker, "AGENT_RUNTIME_URL", "http://runtime.internal/execute")
    monkeypatch.setattr(worker, "AGENT_RUNTIME_TOKEN", "x" * 40)
    try:
        worker._validate_runtime_endpoint()
    except RuntimeError as exc:
        assert "HTTPS" in str(exc)
    else:
        raise AssertionError("non-local HTTP runtime endpoint must be rejected")


def test_agent_runtime_invocation_does_not_forward_worker_lease_secret(monkeypatch):
    captured = {}
    def fake_request(url, method, payload=None, token=None, timeout=20, headers=None):
        captured.update({"url": url, "method": method, "payload": payload, "token": token, "timeout": timeout, "headers": headers})
        return {"outcome": "SUCCEEDED", "summary": "Agent completed implementation", "artifacts": [{"artifact_key": "commit-main", "artifact_type": "git_commit", "title": "Implementation commit", "uri": "https://git.example/commit/abc1234", "commit_sha": "abc1234"}]}
    monkeypatch.setattr(worker, "AGENT_RUNTIME_URL", "https://agent-runtime.example/execute")
    monkeypatch.setattr(worker, "AGENT_RUNTIME_TOKEN", "runtime-secret-" + "x" * 40)
    monkeypatch.setattr(worker, "_request", fake_request)
    context_calls = []
    def fake_context_call(method, path, payload=None, timeout=20):
        context_calls.append((method, path, payload, timeout))
        return {"task": {"id": "task-a", "title": "Implement API"},
                "requirement": {"title": "Approved requirement"}}
    monkeypatch.setattr(worker, "call", fake_context_call)
    monkeypatch.setattr(worker, "_heartbeat_until_stopped", lambda item, stop: stop.wait(0.01))
    item = {
        "id": "execution-1", "lease_token": "daep-private-lease-token",
        "tenant_id": "tenant-a", "project_id": "project-a", "task_id": "task-a",
        "workflow_run_id": "run-a", "stage_key": "IMPLEMENT",
        "profile_key": "engineering.default", "attempt_count": 2, "timeout_seconds": 90,
    }
    outcome, summary, artifacts = worker.execute_agent_item(item)
    assert outcome == "SUCCEEDED"
    assert summary == "Agent completed implementation"
    assert artifacts[0]["artifact_key"] == "commit-main"
    assert captured["payload"]["protocol"] == "daep.agent-execution.v1"
    assert captured["payload"]["idempotency_key"] == "execution-1"
    assert captured["payload"]["context"]["task"]["title"] == "Implement API"
    assert len(context_calls) == 1
    assert context_calls[0][1] == "/internal/v1/workflow-agent-executions/execution-1/context"
    assert context_calls[0][2]["lease_token"] == "daep-private-lease-token"
    assert "lease_token" not in captured["payload"]
    assert captured["token"] == worker.AGENT_RUNTIME_TOKEN
    assert captured["headers"]["Idempotency-Key"] == "execution-1"


def test_agent_runtime_response_is_validated(monkeypatch):
    monkeypatch.setattr(worker, "AGENT_RUNTIME_URL", "https://agent-runtime.example/execute")
    monkeypatch.setattr(worker, "AGENT_RUNTIME_TOKEN", "runtime-secret-" + "x" * 40)
    monkeypatch.setattr(worker, "_request", lambda *args, **kwargs: {"outcome": "UNKNOWN", "summary": "bad"})
    monkeypatch.setattr(worker, "call", lambda *args, **kwargs: {"task": {"id": "task-a"}})
    monkeypatch.setattr(worker, "_heartbeat_until_stopped", lambda item, stop: stop.wait(0.01))
    item = {
        "id": "execution-2", "lease_token": "lease", "tenant_id": "tenant-a",
        "project_id": "project-a", "task_id": "task-a", "workflow_run_id": "run-a",
        "stage_key": "IMPLEMENT", "profile_key": "engineering.default",
    }
    try:
        worker.execute_agent_item(item)
    except ValueError as exc:
        assert "outcome" in str(exc)
    else:
        raise AssertionError("invalid Runtime outcome must be rejected")


def test_agent_execution_poll_is_opt_in(monkeypatch):
    monkeypatch.setattr(worker, "AGENT_RUNTIME_URL", "")
    monkeypatch.setattr(worker, "call", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not poll")))
    assert worker.process_agent_executions() == 0
