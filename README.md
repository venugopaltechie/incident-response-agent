# Incident Response Agent

An AI on-call engineer. When a production alert fires it reads logs, metrics and recent git commits, finds the
likely root cause, **proposes** a rollback, waits for **human approval**, executes and verifies the fix, then
writes a postmortem. Everything runs locally against a fake "payments" service with a planted bad commit.

## Quick start

```bash
pip install -r requirements.txt          # only flask + requests
cp .env.example .env                     # optional: add ANTHROPIC_API_KEY to use real Claude
python run_all.py                        # starts backend, demo service, traffic, watcher
# open http://localhost:8000
```
No API key? It runs in **offline mode** (a scripted investigator that still reads real logs and diffs).
With a key, Claude drives the investigation with tool use. If the API fails mid-incident the agent
automatically falls back to offline mode.

## Architecture

```mermaid
flowchart LR
  T[traffic.py] --> S[Demo payments service<br/>git repo + logs + /metrics]
  W[watcher.py<br/>3 breaches > 20%] -- POST /alerts --> B[Backend API<br/>Flask + SQLite]
  S --> W
  B -- spawns --> A[Agent loop<br/>Claude tool use]
  A -- get_logs / get_metrics /<br/>get_recent_commits / get_commit_diff --> S
  A -- propose_rollback<br/>(record only) --> B
  B -- awaiting_approval --> D[Dashboard]
  D -- Approve / Reject --> B
  B -- git revert + restart<br/>+ smoke test --> S
  B --> P[Postmortem generator]
```

**Safety design:** the agent has no tool that changes production. `propose_rollback` only writes a row.
`git revert` runs in `backend/server.py` and only for an incident in `rolling_back` state with a recorded approver.
Every action lands in the audit log.

## Layout

| Path | Purpose |
|---|---|
| `demo_app/control.py` | Builds the demo git repo (4 commits, 1 bad), manages the service process |
| `demo_app/traffic.py` | Synthetic traffic (half of checkout clients omit `currency`) |
| `monitor/watcher.py` | Alert trigger |
| `agent/tools.py`, `tool_schemas.py` | The 6 tools + final `submit_diagnosis` |
| `agent/agent.py`, `prompts.py`, `llm.py` | Investigation loop, system prompt, Claude + offline clients |
| `agent/postmortem.py` | Claude-written postmortem (template fallback) |
| `backend/server.py`, `db.py` | API, approval flow, rollback + verification, SQLite |
| `dashboard/index.html` | Live UI (no build step) |
| `tests/` | `e2e_test.py` (full flow), `resilience_test.py` (API failure, rejection) |

## Run the tests
```bash
python tests/e2e_test.py
python tests/resilience_test.py
```

## Demo controls
Dashboard buttons: **Deploy bad release** (fast-forwards production to the buggy release), **Simulate alert**
(if the watcher is slow), **Reset demo**. API: `POST /demo/deploy_bad`, `/demo/reset`, `/simulate_alert`.

## API
`POST /alerts` · `GET /incidents` · `GET /incidents/<id>` · `POST /incidents/<id>/approve|reject` ·
`GET /incidents/<id>/postmortem` · `GET /api/state`

## Configuration (`.env`)
`ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` (model name comes from env), `LLM_MODE` (auto|anthropic|mock),
`SLACK_WEBHOOK_URL`, `ERROR_THRESHOLD`, `WATCH_INTERVAL`, `VERIFY_SECONDS`, ports.
