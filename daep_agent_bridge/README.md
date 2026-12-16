# DAEP Local Member Inbox Bridge

This optional workstation-side process reads the member durable inbox and forwards messages to a local command. It does **not** create, host, supervise, or wake an Agent Runtime.

Environment:
- `DAEP_API_URL`
- `DAEP_MEMBER_TOKEN` (the human Member credential for their inbox; never an Agent, Worker or platform token)
- `DAEP_AGENT_COMMAND` (argv-style command; no shell execution)
- `DAEP_AGENT_CURSOR_FILE`
- `DAEP_AGENT_POLL_SECONDS`
- `DAEP_AGENT_BATCH`

The bridge ACKs only after the local command exits with status 0. If dispatch fails, the message remains pending and is retried.

Example:
```
DAEP_API_URL=http://127.0.0.1:8000 \
DAEP_MEMBER_TOKEN=... \
DAEP_AGENT_COMMAND='python local_agent_entry.py' \
python -m daep_agent_bridge.bridge
```
The message JSON is supplied on stdin to the configured command.


For multi-member projects, each member may create and bind a first-class Agent through DAEP, then connect the local MCP adapter with its one-time-issued Agent Token. If a Member credential was previously configured under `DAEP_AGENT_TOKEN`, move it to `DAEP_MEMBER_TOKEN`; the bridge no longer reads credentials from the old variable. First-class Agents should use their separate MCP tools for assigned work and review feedback, not this bridge.
