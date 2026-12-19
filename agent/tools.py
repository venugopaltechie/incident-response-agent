"""Tools the agent can call. Every tool returns a string (JSON where possible) and never raises.

SAFETY: no tool here can change production. `propose_rollback` only RECORDS a proposal;
the actual `git revert` lives in backend/server.py and requires an approved incident.
"""
import json
import re
from collections import Counter, deque
from datetime import datetime, timedelta, timezone

import requests

import config
from backend import db
from demo_app import control

SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def _resolve_sha(sha: str) -> str | None:
    """Validate a commit sha and return its full form (or None)."""
    if not SHA_RE.match(sha or ""):
        return None
    rc, out = control.git("rev-parse", "--verify", f"{sha}^{{commit}}")
    return out if rc == 0 else None


def get_logs(service: str = config.SERVICE_NAME, minutes: int = 5, level: str | None = None) -> str:
    """Recent log lines (capped at 100) plus a summary of the most common errors."""
    if not config.APP_LOG.exists():
        return json.dumps({"error": "log file not found"})
    minutes = min(max(int(minutes), 1), 120)
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    with config.APP_LOG.open() as fh:
        raw = deque(fh, maxlen=5000)
    rows = []
    for line in raw:
        try:
            rec = json.loads(line)
            ts = datetime.fromisoformat(rec["ts"])
        except (ValueError, KeyError):
            continue
        if ts < cutoff or (level and rec["level"] != level.upper()):
            continue
        rows.append(rec)
    errors = [r for r in rows if r["level"] == "ERROR"]
    top = Counter(r["message"] for r in errors).most_common(5)
    summary = [{"message": m, "count": c,
                "first_seen": min(r["ts"] for r in errors if r["message"] == m),
                "last_seen": max(r["ts"] for r in errors if r["message"] == m)} for m, c in top]
    picked = errors[-60:] + [r for r in rows if r["level"] != "ERROR"][-40:]
    picked.sort(key=lambda r: r["ts"])
    fmt = [f'{r["ts"]} {r["level"]} {r["endpoint"]} {r["status"]} {r["message"]}' for r in picked[-100:]]
    return json.dumps({"service": service, "window_minutes": minutes, "total_lines": len(rows),
                       "error_lines": len(errors), "top_errors": summary, "lines": fmt})


def get_metrics(service: str = config.SERVICE_NAME) -> str:
    """Current error rate (%), latency and request count from the service's /metrics endpoint."""
    try:
        m = requests.get(f"{config.DEMO_URL}/metrics", timeout=3).json()
        m["head_commit"] = control.head_info()
        return json.dumps(m)
    except requests.RequestException as exc:
        return json.dumps({"error": f"service unreachable: {exc}"})


def get_recent_commits(limit: int = 10) -> str:
    """Most recent commits on the deployed branch (newest first)."""
    limit = min(max(int(limit), 1), 30)
    rc, out = control.git("log", f"-{limit}", "--format=%H%x1f%an%x1f%aI%x1f%s")
    if rc != 0:
        return json.dumps({"error": out})
    commits = []
    for i, line in enumerate(out.splitlines()):
        sha, author, when, msg = line.split("\x1f")
        commits.append({"sha": sha, "short": sha[:7], "author": author, "time": when,
                        "message": msg, "is_head": i == 0})
    return json.dumps(commits)


def get_commit_diff(sha: str) -> str:
    """Files changed and the patch of a single commit (truncated to 8000 chars)."""
    full = _resolve_sha(sha)
    if not full:
        return f"ERROR: unknown or invalid commit sha {sha!r}"
    rc, out = control.git("show", "--stat", "--patch", "--format=commit %h%nAuthor: %an%nDate: %aI%n%n    %s%n", full)
    if rc != 0:
        return f"ERROR: {out}"
    return out[:8000] + ("\n...[truncated]" if len(out) > 8000 else "")


def propose_rollback(sha: str, reason: str, incident_id: int | None = None) -> str:
    """Record a rollback proposal. Does NOT execute anything; a human must approve it."""
    full = _resolve_sha(sha)
    if not full:
        return f"ERROR: unknown or invalid commit sha {sha!r}"
    rc, _ = control.git("merge-base", "--is-ancestor", full, "HEAD")
    if rc != 0:
        return "ERROR: that commit is not part of the currently deployed history"
    if incident_id is not None:
        db.update_incident(incident_id, suspect_sha=full,
                           proposed_action=f"Revert commit {full[:7]}: {reason}")
    return f"Rollback of {full[:7]} PROPOSED (not executed). Waiting for human approval."


def notify(message: str, incident_id: int | None = None) -> str:
    """Print to console and post to Slack if SLACK_WEBHOOK_URL is configured."""
    print(f"[NOTIFY] {message}", flush=True)
    if config.SLACK_WEBHOOK_URL:
        try:
            requests.post(config.SLACK_WEBHOOK_URL, json={"text": message}, timeout=5)
        except requests.RequestException as exc:
            return f"console only (slack failed: {exc})"
    return "notification sent"


def log_stats() -> dict:
    """Used by the postmortem: when errors started/stopped and how many there were."""
    if not config.APP_LOG.exists():
        return {}
    errs = []
    for line in config.APP_LOG.read_text().splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("level") == "ERROR":
            errs.append(rec["ts"])
    return {"error_count": len(errs), "first_error": errs[0] if errs else None,
            "last_error": errs[-1] if errs else None}


def run_tool(name: str, args: dict, incident_id: int | None = None) -> str:
    """Dispatch a tool call from the model. Never raises."""
    try:
        if name == "get_logs":
            return get_logs(args.get("service", config.SERVICE_NAME), args.get("minutes", 5), args.get("level"))
        if name == "get_metrics":
            return get_metrics(args.get("service", config.SERVICE_NAME))
        if name == "get_recent_commits":
            return get_recent_commits(args.get("limit", 10))
        if name == "get_commit_diff":
            return get_commit_diff(args.get("sha", ""))
        if name == "propose_rollback":
            return propose_rollback(args.get("sha", ""), args.get("reason", ""), incident_id)
        if name == "notify":
            return notify(args.get("message", ""), incident_id)
        return f"ERROR: unknown tool {name!r}"
    except Exception as exc:  # noqa: BLE001 - tools must never crash the agent
        return f"ERROR: {type(exc).__name__}: {exc}"
