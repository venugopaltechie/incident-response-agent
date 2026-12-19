"""The investigation loop: alert -> tool calls -> structured diagnosis -> awaiting human approval."""
import json

import config
from agent import tools
from agent.llm import LLMError, MockLLM, get_llm
from agent.prompts import SYSTEM_PROMPT, first_message
from agent.tool_schemas import TOOL_SCHEMAS
from backend import db


def _run(incident_id: int, llm, incident: dict) -> bool:
    """Run one investigation. Returns True when a diagnosis was submitted."""
    messages = [{"role": "user", "content": first_message(incident_id, incident["service"], incident["error_rate"])}]
    nudged = False
    for _ in range(config.MAX_AGENT_ITERATIONS):
        resp = llm.create(SYSTEM_PROMPT, messages, TOOL_SCHEMAS)
        content = resp["content"]
        messages.append({"role": "assistant", "content": content})

        for block in content:
            if block["type"] == "text" and block["text"].strip():
                db.add_step(incident_id, "thought", output=block["text"].strip())

        calls = [b for b in content if b["type"] == "tool_use"]
        if not calls:
            if nudged:
                return False
            nudged = True
            messages.append({"role": "user", "content": "Please finish by calling submit_diagnosis."})
            continue

        results = []
        for call in calls:
            name, args = call["name"], call["input"]
            if name == "submit_diagnosis":
                _record_diagnosis(incident_id, args)
                db.add_step(incident_id, "diagnosis", "submit_diagnosis", args,
                            f"root cause: {args.get('root_cause')} (confidence {args.get('confidence')})")
                return True
            output = tools.run_tool(name, args, incident_id)
            db.add_step(incident_id, "tool", name, args, output)
            results.append({"type": "tool_result", "tool_use_id": call["id"], "content": output})
        messages.append({"role": "user", "content": results})
    return False


def _record_diagnosis(incident_id: int, d: dict) -> None:
    sha = (d.get("suspect_commit_sha") or "").strip()
    full = tools._resolve_sha(sha) if sha else None
    confidence = int(d.get("confidence") or 0)
    db.update_incident(incident_id, root_cause=d.get("root_cause", ""), evidence=d.get("evidence", []),
                       confidence=confidence, uncertainties=d.get("uncertainties", []),
                       diagnosed_at=db.now())
    if full and confidence >= 50:
        # make sure a proposal exists even if the model forgot to call propose_rollback
        inc = db.get_incident(incident_id)
        if inc["suspect_sha"] != full:
            tools.propose_rollback(full, d.get("recommended_action", "suspected cause"), incident_id)
        db.update_incident(incident_id, status="awaiting_approval")
        db.add_audit(incident_id, "agent", "diagnosis_submitted", f"suspect={full[:7]} confidence={confidence}")
        tools.notify(f"Incident #{incident_id}: suspect commit {full[:7]} ({confidence}% confidence). "
                     f"Approval needed to roll back.", incident_id)
    else:
        db.update_incident(incident_id, status="needs_human",
                           proposed_action=d.get("recommended_action", "Escalate to a human engineer."))
        db.add_audit(incident_id, "agent", "escalated", f"low confidence ({confidence}) or no suspect commit")
        tools.notify(f"Incident #{incident_id}: no confident root cause. A human must investigate.", incident_id)


def investigate(incident_id: int) -> None:
    """Entry point (run in a background thread). Falls back to offline reasoning if the API fails."""
    incident = db.get_incident(incident_id)
    try:
        llm = get_llm()
        db.update_incident(incident_id, llm_mode=llm.label)
        try:
            ok = _run(incident_id, llm, incident)
        except LLMError as exc:
            db.add_step(incident_id, "system", output=f"LLM unavailable ({exc}). Switching to offline reasoner.")
            db.update_incident(incident_id, llm_mode="offline (fallback)")
            ok = _run(incident_id, MockLLM(), incident)
        if not ok:
            db.update_incident(incident_id, status="needs_human")
            db.add_audit(incident_id, "agent", "escalated", "no diagnosis within iteration limit")
    except Exception as exc:  # noqa: BLE001
        db.add_step(incident_id, "system", output=f"Agent crashed: {type(exc).__name__}: {exc}")
        db.update_incident(incident_id, status="needs_human")
        db.add_audit(incident_id, "agent", "crashed", str(exc))
