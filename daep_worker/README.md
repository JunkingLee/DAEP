# DAEP Outbox Worker

This process is deliberately outside the Agent Runtime. It claims durable outbox records from DAEP and delivers them to an HTTP broker gateway, then acknowledges the outbox lease. Failed delivery is returned to DAEP for exponential retry; after the configured terminal threshold the record becomes `DEAD`.

Required environment:

- `DAEP_API_URL`
- `DAEP_WORKER_TOKEN` (at least 32 characters; separate from `DAEP_ADMIN_TOKEN`)
- `DAEP_BROKER_WEBHOOK_URL`

The worker uses only the dedicated worker credential for `/internal/v1/outbox/*`. It must not be given the platform administrator token.

This is **at-least-once** delivery. The downstream broker/gateway must deduplicate using the DAEP outbox ID or message ID because a crash after publish and before acknowledgement can cause redelivery.


## Production Compose deployment

The worker is intentionally opt-in behind the `broker` Compose profile. A plain
`docker compose -f compose.production.yaml up -d` does **not** start it.

For production Outbox delivery and periodic CollaborationGrant reminder/expiry
processing, configure both `DAEP_BROKER_WEBHOOK_URL` and an independent
`DAEP_BROKER_WEBHOOK_TOKEN` (at least 32 characters), then start it explicitly:

```bash
docker compose -f compose.production.yaml --profile broker up -d daep-worker
docker compose -f compose.production.yaml ps
```

The broker/gateway must deduplicate deliveries by DAEP Outbox ID or message ID:
delivery is at-least-once. Without a running worker, Outbox events remain
unprocessed and scheduled grant reminders/expiry materialization do not run.


## Optional Agent Runtime execution adapter

The same Worker can also execute Workflow Agent runs when an external Agent Runtime
is explicitly configured. Set:

- `DAEP_AGENT_RUNTIME_URL`: HTTPS endpoint implementing the DAEP execution protocol
  (plain HTTP is accepted only for localhost development).
- `DAEP_AGENT_RUNTIME_TOKEN`: independent bearer credential with at least 32 characters.

If `DAEP_AGENT_RUNTIME_URL` is empty, Agent execution polling is disabled and the
existing Outbox/reminder behavior is unchanged.

For each claimed execution, the Worker sends a JSON request with protocol
`daep.agent-execution.v1`, execution/idempotency ID, profile key, tenant/project/task
scope, Workflow Run/stage, attempt number, and timeout. It does **not** forward the
DAEP Worker credential or lease token. The Runtime must return JSON containing
`outcome` (`SUCCEEDED` or `FAILED`) and a non-empty `summary` (up to 2,000
characters). The Worker renews the DAEP lease while the Runtime call is in progress
and reports the result through the lease-protected DAEP result endpoint.

The adapter intentionally does not send task descriptions, source files, prompts,
or user credentials yet. A Runtime integration must obtain any additional context
through separately authorized DAEP APIs. A Worker-reported `SUCCEEDED` remains
pending business acceptance; it does not mark the Task or Workflow Run accepted.

Example Runtime request:

```json
{
  "protocol": "daep.agent-execution.v1",
  "execution_id": "execution-id",
  "idempotency_key": "execution-id",
  "profile_key": "engineering.default",
  "tenant_id": "tenant-id",
  "project_id": "project-id",
  "task_id": "task-id",
  "workflow_run_id": "workflow-run-id",
  "stage_key": "IMPLEMENT",
  "attempt": 1,
  "timeout_seconds": 120
}
```

Example response:

```json
{"outcome":"SUCCEEDED","summary":"Implementation completed; awaiting review.","artifacts":[{"artifact_key":"commit-main","artifact_type":"git_commit","title":"Implementation commit","uri":"https://git.example/commit/abc1234","commit_sha":"abc1234","metadata":{"branch":"feature/example"}}]}
```


### Lease-scoped execution context

Before invoking the Agent Runtime, the Worker retrieves
`POST /internal/v1/workflow-agent-executions/{execution_id}/context` using its
Worker bearer credential and the current `worker_id` / `lease_token`. DAEP checks
that the lease is still live and owned by that Worker, then returns only the linked
project name, Task title/description/status, Requirement title/description/acceptance
criteria, and Workflow execution identifiers. Access is recorded as
`workflow.agent_execution.context_accessed`; the audit event contains field names and
scope IDs, not the Task or Requirement text.

The context endpoint rejects missing, expired, replaced, or differently owned leases.
The Worker passes the returned context to the Runtime as the `context` property of
the `daep.agent-execution.v1` request. It never forwards the DAEP lease token to the
Agent Runtime. The context is a read-only snapshot: artifact write APIs and business
acceptance remain separate future steps.
