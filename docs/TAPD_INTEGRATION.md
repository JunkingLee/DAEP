# TAPD integration — RC81

DAEP can publish a human-managed SDLC feedback item as a TAPD bug through the TAPD Open API.

## Configuration

Set these values in the deployment secret manager or `.env` (never commit real credentials):

- `DAEP_TAPD_API_USER`: TAPD API account
- `DAEP_TAPD_API_PASSWORD`: TAPD API password
- `DAEP_TAPD_WORKSPACE_ID`: numeric TAPD workspace ID

RC81 currently uses one configured TAPD workspace for all DAEP projects. Per-project workspace mapping and per-tenant credential vaulting are intentionally not implied by this global configuration.

The API service receives the three TAPD variables. The Worker is enabled for TAPD polling automatically when `DAEP_TAPD_API_USER` is configured. Start the Worker with the existing broker profile:

```bash
docker compose -f compose.production.yaml --profile broker up -d daep-worker
```

The worker also continues to deliver Outbox events and process other scheduled work. TAPD polling is skipped when the integration is not enabled.

## Flow

1. A project owner, manager, or reviewer selects **同步到 TAPD** on an SDLC feedback item.
2. DAEP changes the item to `PENDING`; it does not call TAPD from the browser request.
3. The background Worker calls `POST /internal/v1/workflow-feedback-items/tapd/dispatch`.
4. DAEP searches the configured workspace for the stable marker `[DAEP-FEEDBACK:<feedback-id>]` before creating a bug. A retry therefore reuses a previously created bug when the marker can be found.
5. Success stores the TAPD bug ID and link. Transient errors use exponential backoff (30 seconds, doubling up to one hour); after eight attempts the item enters `DEAD`. Non-retryable TAPD errors also enter `DEAD`.
6. Every queue, success, and failure transition is recorded in the source Agent Execution event history.

## Delivery semantics and safety

- TAPD calls use HTTP Basic Auth over HTTPS to `https://api.tapd.cn`.
- DAEP does not expose TAPD credentials to the browser or Worker.
- The local feedback item is the idempotency key. A stable marker in the TAPD bug description is searched before create to reduce duplicates after ambiguous network outcomes.
- TAPD's create API does not provide a transactional idempotency guarantee. If a newly created bug is not immediately searchable due to TAPD indexing delay, an operator should inspect the TAPD workspace before manually retrying a terminal item.
- TAPD synchronization never changes the DAEP feedback status, approves an artifact, retries an Agent, or advances/rewinds a Workflow.
- RC81 is outbound synchronization. Inbound TAPD Webhook verification and automatic external-status reconciliation are a subsequent phase.

## Operational endpoints

- Member action: `POST /api/v1/projects/{project_id}/workflow-feedback-items/{item_id}/tapd-sync`
- Worker dispatch: `POST /internal/v1/workflow-feedback-items/tapd/dispatch` (requires `DAEP_WORKER_TOKEN`)