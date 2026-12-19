"""Postmortem generator: Claude writes it from recorded facts; a deterministic template is the fallback."""
import json
from datetime import datetime

from agent import tools
from agent.llm import AnthropicLLM, LLMError, get_llm
from agent.prompts import POSTMORTEM_SYSTEM
from backend import db


def _fmt(ts: str | None) -> str:
    return ts.replace("T", " ")[:19] + " UTC" if ts else "not recorded"


def _seconds(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    return int((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds())


def collect_facts(incident_id: int) -> dict:
    inc = db.get_incident(incident_id)
    steps = db.get_steps(incident_id)
    audit = db.get_audit(incident_id)
    stats = tools.log_stats()
    return {
        "incident_id": incident_id, "service": inc["service"], "status": inc["status"],
        "alert_error_rate_percent": inc["error_rate"], "alert_time": inc["created_at"],
        "first_error_in_logs": stats.get("first_error"), "last_error_in_logs": stats.get("last_error"),
        "total_error_log_lines": stats.get("error_count"),
        "diagnosis_time": inc["diagnosed_at"], "root_cause": inc["root_cause"],
        "evidence": inc["evidence"], "confidence": inc["confidence"], "uncertainties": inc["uncertainties"],
        "suspect_commit": inc["suspect_sha"], "proposed_action": inc["proposed_action"],
        "approved_by": inc["approved_by"], "approved_at": inc["decided_at"],
        "rollback_output": (inc["rollback_output"] or "")[:300],
        "error_rate_after_rollback_percent": inc["post_error_rate"], "resolved_at": inc["resolved_at"],
        "seconds_alert_to_diagnosis": _seconds(inc["created_at"], inc["diagnosed_at"]),
        "seconds_alert_to_resolution": _seconds(inc["created_at"], inc["resolved_at"]),
        "investigation_tools_used": [s["tool"] for s in steps if s["kind"] == "tool"],
        "audit_log": audit, "agent_mode": inc["llm_mode"],
    }


def template_postmortem(f: dict) -> str:
    ttd, ttr = f["seconds_alert_to_diagnosis"], f["seconds_alert_to_resolution"]
    sha = (f["suspect_commit"] or "")[:7] or "unknown"
    ev = "\n".join(f"- {e}" for e in f["evidence"]) or "- not recorded"
    return f"""# Postmortem: Incident #{f['incident_id']} ({f['service']})

## Summary
The `{f['service']}` service breached its error-rate alert ({f['alert_error_rate_percent']}%). The agent diagnosed the \
cause, a human approved a rollback of commit `{sha}`, and the service recovered (status: **{f['status']}**).

## Impact
- Alert fired at an error rate of {f['alert_error_rate_percent']}%.
- {f['total_error_log_lines']} error log lines recorded between {_fmt(f['first_error_in_logs'])} and {_fmt(f['last_error_in_logs'])}.
- Error rate after rollback: {f['error_rate_after_rollback_percent']}%.

## Timeline
- {_fmt(f['first_error_in_logs'])}: first error in the logs
- {_fmt(f['alert_time'])}: alert received, agent investigation started
- {_fmt(f['diagnosis_time'])}: diagnosis submitted ({ttd if ttd is not None else 'n/a'}s after alert)
- {_fmt(f['approved_at'])}: rollback approved by {f['approved_by'] or 'not recorded'}
- {_fmt(f['resolved_at'])}: service verified healthy ({ttr if ttr is not None else 'n/a'}s after alert)

## Root Cause
{f['root_cause']}

Evidence (confidence {f['confidence']}%):
{ev}

## How It Was Fixed
Commit `{sha}` was reverted with `git revert` after human approval and the service was restarted, then verified \
with a smoke test and live metrics.

## What Went Well
- Automatic detection and diagnosis in {ttd if ttd is not None else 'n/a'} seconds using tools: {', '.join(f['investigation_tools_used']) or 'n/a'}.
- No change reached production without human approval; every step is in the audit log.

## Action Items to Prevent Recurrence (suggestions)
- Add a test that posts a checkout request without optional fields (e.g. `currency`).
- Gate deploys on a canary / smoke test against realistic client payloads.
- Make new required request fields backwards-compatible (default values) before enforcing them.
"""


def generate(incident_id: int) -> str:
    facts = collect_facts(incident_id)
    try:
        llm = get_llm()
        if not isinstance(llm, AnthropicLLM):
            raise LLMError("offline")
        md = llm.text(POSTMORTEM_SYSTEM, "Incident facts (JSON):\n" + json.dumps(facts, indent=2, default=str))
        if len(md.strip()) < 200:
            raise LLMError("postmortem too short")
    except LLMError:
        md = template_postmortem(facts)
    db.update_incident(incident_id, postmortem=md)
    db.add_audit(incident_id, "agent", "postmortem_generated", "")
    return md
