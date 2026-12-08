"""DAEP background Worker for Outbox delivery and Agent Runtime execution."""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = os.getenv("DAEP_API_URL", "http://127.0.0.1:8000").rstrip("/")
TOKEN = os.getenv("DAEP_WORKER_TOKEN", "")
WORKER_ID = os.getenv("DAEP_WORKER_ID", "worker-" + uuid.uuid4().hex[:8])
BATCH = max(1, min(int(os.getenv("DAEP_WORKER_BATCH", "20")), 100))
LEASE = max(10, min(int(os.getenv("DAEP_WORKER_LEASE_SECONDS", "60")), 900))
POLL = max(1, int(os.getenv("DAEP_WORKER_POLL_SECONDS", "2")))
DEST = os.getenv("DAEP_BROKER_WEBHOOK_URL", "")
BROKER_TOKEN = os.getenv("DAEP_BROKER_WEBHOOK_TOKEN", "")
TAPD_ENABLED = os.getenv("DAEP_TAPD_ENABLED", "").lower() == "true"
AGENT_RUNTIME_URL = os.getenv("DAEP_AGENT_RUNTIME_URL", "").strip().rstrip("/")
AGENT_RUNTIME_TOKEN = os.getenv("DAEP_AGENT_RUNTIME_TOKEN", "")


def _request(url, method, payload=None, token=None, timeout=20, headers=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request_headers = {"Content-Type": "application/json"}
    if token:
        request_headers["Authorization"] = "Bearer " + token
    request_headers.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}


def call(method, path, payload=None, timeout=20):
    return _request(API + path, method, payload, TOKEN, timeout=timeout)


def deliver(item):
    # A transport-neutral HTTP sink. The sink may be an internal broker gateway,
    # queue bridge, or service that translates the envelope to Kafka/RabbitMQ/etc.
    if not DEST:
        raise RuntimeError("DAEP_BROKER_WEBHOOK_URL is not configured")
    if len(BROKER_TOKEN) < 32:
        raise RuntimeError("DAEP_BROKER_WEBHOOK_TOKEN with at least 32 characters is required")
    _request(
        DEST, "POST", item["payload"], BROKER_TOKEN, timeout=20,
        headers={
            "X-DAEP-Event-Type": item["event_type"],
            "X-DAEP-Outbox-ID": item["id"],
            "X-DAEP-Delivery-Attempt": str(item["attempts"]),
            "X-DAEP-Message-ID": item["payload"].get("message_id", ""),
        },
    )


def _validate_runtime_endpoint():
    if not AGENT_RUNTIME_URL:
        raise RuntimeError("DAEP_AGENT_RUNTIME_URL is not configured")
    parsed = urllib.parse.urlparse(AGENT_RUNTIME_URL)
    local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not local_http:
        raise RuntimeError("Agent Runtime endpoint must use HTTPS (HTTP is allowed only for localhost)")
    if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError("Agent Runtime endpoint URL is invalid")
    if len(AGENT_RUNTIME_TOKEN) < 32:
        raise RuntimeError("DAEP_AGENT_RUNTIME_TOKEN with at least 32 characters is required")


def _heartbeat_until_stopped(item, stop):
    interval = max(3, LEASE // 3)
    while not stop.wait(interval):
        try:
            call(
                "POST",
                f"/internal/v1/workflow-agent-executions/{item['id']}/heartbeat",
                {
                    "worker_id": WORKER_ID,
                    "lease_token": item["lease_token"],
                    "lease_seconds": LEASE,
                },
            )
        except Exception as exc:
            # Do not log credentials, request bodies, or remote error payloads.
            print(f"[daep-worker] execution heartbeat failed ({type(exc).__name__})", flush=True)
            return


def execute_agent_item(item):
    """Invoke the configured Agent Runtime without forwarding DAEP lease secrets."""
    _validate_runtime_endpoint()
    stop = threading.Event()
    heartbeat = threading.Thread(target=_heartbeat_until_stopped, args=(item, stop), daemon=True)
    heartbeat.start()
    timeout = max(1, min(int(item.get("timeout_seconds") or 120), 3600))
    try:
        execution_context = call(
            "POST",
            f"/internal/v1/workflow-agent-executions/{item['id']}/context",
            {"worker_id": WORKER_ID, "lease_token": item["lease_token"]},
            timeout=20,
        )
    except Exception:
        stop.set()
        heartbeat.join(timeout=2)
        raise
    request_payload = {
        "protocol": "daep.agent-execution.v1",
        "execution_id": item["id"],
        "idempotency_key": item["id"],
        "profile_key": item["profile_key"],
        "tenant_id": item["tenant_id"],
        "project_id": item["project_id"],
        "task_id": item["task_id"],
        "workflow_run_id": item["workflow_run_id"],
        "stage_key": item["stage_key"],
        "attempt": item.get("attempt_count", 1),
        "timeout_seconds": timeout,
        "context": execution_context,
    }
    try:
        response = _request(
            AGENT_RUNTIME_URL, "POST", request_payload, AGENT_RUNTIME_TOKEN,
            timeout=timeout,
            headers={"Idempotency-Key": item["id"]},
        )
    finally:
        stop.set()
        heartbeat.join(timeout=2)

    outcome = str(response.get("outcome") or "").strip().upper()
    summary = str(response.get("summary") or "").strip()
    if outcome not in {"SUCCEEDED", "FAILED"}:
        raise ValueError("Agent Runtime response outcome must be SUCCEEDED or FAILED")
    if not summary or len(summary) > 2000:
        raise ValueError("Agent Runtime response summary must be 1-2000 characters")
    artifacts = response.get("artifacts", [])
    if not isinstance(artifacts, list) or len(artifacts) > 20:
        raise ValueError("Agent Runtime response artifacts must be a list of at most 20 items")
    try:
        encoded_artifacts = json.dumps(artifacts, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Agent Runtime response artifacts must be JSON-compatible") from exc
    if len(encoded_artifacts.encode("utf-8")) > 65536:
        raise ValueError("Agent Runtime response artifacts exceed the 64 KiB limit")
    if any(not isinstance(artifact, dict) for artifact in artifacts):
        raise ValueError("Each Agent Runtime artifact must be an object")
    return outcome, summary, artifacts


def process_agent_executions():
    """Claim and execute Agent runs only when an explicit Runtime is configured."""
    if not AGENT_RUNTIME_URL:
        return 0
    result = call(
        "POST", "/internal/v1/workflow-agent-executions/claim",
        {"worker_id": WORKER_ID, "limit": min(BATCH, 50), "lease_seconds": LEASE},
    )
    items = result.get("items", [])
    for item in items:
        try:
            outcome, summary, artifacts = execute_agent_item(item)
        except Exception as exc:
            # Keep failure reports useful but avoid persisting remote exception text,
            # which may contain URLs, request fragments, or credentials.
            outcome = "FAILED"
            summary = f"Agent Runtime invocation failed ({type(exc).__name__})."
            artifacts = []
        try:
            call(
                "POST", f"/internal/v1/workflow-agent-executions/{item['id']}/result",
                {
                    "worker_id": WORKER_ID,
                    "lease_token": item["lease_token"],
                    "outcome": outcome,
                    "summary": summary,
                    "artifacts": artifacts,
                },
            )
        except Exception as exc:
            print(f"[daep-worker] execution result report failed ({type(exc).__name__})", flush=True)
    return len(items)


def run_once():
    result = call("POST", "/internal/v1/outbox/claim", {"worker_id": WORKER_ID, "limit": BATCH, "lease_seconds": LEASE})
    for item in result.get("items", []):
        try:
            deliver(item)
            call("POST", f"/internal/v1/outbox/{item['id']}/complete", {"worker_id": WORKER_ID, "lease_token": item["lease_token"]})
        except Exception as exc:
            try:
                call("POST", f"/internal/v1/outbox/{item['id']}/fail", {"worker_id": WORKER_ID, "lease_token": item["lease_token"], "error": str(exc)[:2000]})
            except Exception:
                pass
    try:
        reminders = call("POST", "/internal/v1/collaboration-grants/reminders/dispatch", {})
        if reminders.get("dispatched"):
            print(f"[daep-worker] queued {reminders['dispatched']} collaboration grant reminder(s)", flush=True)
    except Exception as exc:
        # Reminder scheduling must not block durable outbox delivery.
        print(f"[daep-worker] collaboration reminder dispatch failed ({type(exc).__name__})", flush=True)
    try:
        reminders = call("POST", "/internal/v1/workflow-agent-executions/interventions/reminders/dispatch", {})
        if reminders.get("dispatched"):
            print(f"[daep-worker] queued {reminders['dispatched']} workflow intervention reminder(s)", flush=True)
    except Exception as exc:
        # Reminder dispatch is best-effort and must not block durable Outbox delivery.
        print(f"[daep-worker] workflow intervention reminder dispatch failed ({type(exc).__name__})", flush=True)
    if TAPD_ENABLED:
        try:
            tapd = call("POST", "/internal/v1/workflow-feedback-items/tapd/dispatch", {"limit": min(BATCH, 50)})
            if tapd.get("count"):
                print(f"[daep-worker] processed {tapd['count']} TAPD feedback sync item(s)", flush=True)
        except Exception as exc:
            # TAPD is optional; failures must not block Outbox or Agent work.
            print(f"[daep-worker] TAPD feedback sync failed ({type(exc).__name__})", flush=True)
    try:
        process_agent_executions()
    except Exception as exc:
        # Agent execution is optional and must not block Outbox delivery.
        print(f"[daep-worker] Agent Runtime polling failed ({type(exc).__name__})", flush=True)
    return result.get("count", 0)


def main():
    if len(TOKEN) < 32:
        raise SystemExit("DAEP_WORKER_TOKEN with at least 32 characters is required")
    if AGENT_RUNTIME_URL:
        try:
            _validate_runtime_endpoint()
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from exc
    while True:
        try:
            run_once()
        except Exception as exc:
            print(f"[daep-worker] {type(exc).__name__}", flush=True)
        time.sleep(POLL)


if __name__ == "__main__":
    main()
