"""Backend API: receives alerts, runs the agent, enforces human approval, executes + verifies rollbacks."""
import atexit
import random
import threading
import time

import requests
from flask import Flask, jsonify, request, send_from_directory

import config
from agent import postmortem
from agent.agent import investigate
from backend import db
from demo_app import control

app = Flask(__name__, static_folder=None)
_open_lock = threading.Lock()
_decision_lock = threading.Lock()


# ------------------------------------------------------------------ helpers
def _open_incident(service: str, error_rate: float, source: str):
    with _open_lock:
        existing = db.active_incident(service)
        if existing:
            return jsonify({"incident_id": existing["id"], "deduplicated": True}), 200
        iid = db.create_incident(service, error_rate, source)
        db.add_audit(iid, source, "alert_received", f"error_rate={error_rate}%")
    threading.Thread(target=investigate, args=(iid,), daemon=True).start()
    return jsonify({"incident_id": iid, "deduplicated": False}), 201


def _demo_state() -> dict:
    try:
        m = requests.get(f"{config.DEMO_URL}/metrics", timeout=1).json()
        return {"up": True, "metrics": m, "head": control.head_info()}
    except requests.RequestException:
        return {"up": False, "metrics": None, "head": control.head_info()}


def _full_incident(inc: dict | None) -> dict | None:
    if not inc:
        return None
    inc["steps"] = db.get_steps(inc["id"])
    inc["audit"] = db.get_audit(inc["id"])
    return inc


def _smoke_test() -> float:
    """Send a realistic mix of checkout payloads; return the failure percentage."""
    fails = 0
    n = 30
    for i in range(n):
        body = {"items": [{"sku": "sku-1", "qty": 1}]}
        if i % 2:
            body["currency"] = "USD"
        try:
            fails += requests.post(f"{config.DEMO_URL}/checkout", json=body, timeout=3).status_code >= 500
        except requests.RequestException:
            fails += 1
    return 100.0 * fails / n


def rollback_worker(iid: int) -> None:
    """Executes the approved rollback, then verifies recovery. Refuses to run without approval."""
    inc = db.get_incident(iid)
    if not inc or inc["status"] != "rolling_back" or not inc["approved_by"] or not inc["suspect_sha"]:
        db.add_audit(iid, "system", "rollback_refused", "incident not in approved state")
        return
    sha = inc["suspect_sha"]
    ok, out = control.revert(sha)
    db.update_incident(iid, rollback_output=out)
    db.add_audit(iid, "system", "git_revert", f"{sha[:7]} ok={ok}")
    if not ok:
        db.update_incident(iid, status="failed")
        return
    control.demo.restart()
    db.add_audit(iid, "system", "service_restarted", "")

    smoke_fail = _smoke_test()
    deadline = time.time() + config.VERIFY_SECONDS
    rate = None
    while time.time() < deadline:
        try:
            m = requests.get(f"{config.DEMO_URL}/metrics", timeout=2).json()
            rate = m["error_rate"]
            if m["request_count"] >= 10 and rate < 5:
                break
        except requests.RequestException:
            pass
        time.sleep(1)
    healthy = smoke_fail < 5 and rate is not None and rate < 5
    db.update_incident(iid, post_error_rate=rate if rate is not None else -1,
                       status="resolved" if healthy else "failed",
                       resolved_at=db.now() if healthy else None)
    db.add_audit(iid, "system", "verification", f"smoke_fail={smoke_fail:.0f}% error_rate={rate}% healthy={healthy}")
    if healthy:
        postmortem.generate(iid)


# ------------------------------------------------------------------ alerts
@app.post("/alerts")
def alerts():
    d = request.get_json(silent=True) or {}
    return _open_incident(d.get("service", config.SERVICE_NAME), float(d.get("error_rate", 0)), d.get("source", "watcher"))


@app.post("/simulate_alert")
def simulate_alert():
    st = _demo_state()
    rate = (st["metrics"] or {}).get("error_rate") or 35.0
    return _open_incident(config.SERVICE_NAME, max(float(rate), 21.0), "simulated")


# ------------------------------------------------------------------ incidents
@app.get("/incidents")
def incidents():
    return jsonify(db.list_incidents())


@app.get("/incidents/<int:iid>")
def incident(iid):
    inc = _full_incident(db.get_incident(iid))
    return (jsonify(inc), 200) if inc else (jsonify({"error": "not found"}), 404)


@app.get("/incidents/<int:iid>/postmortem")
def get_postmortem(iid):
    inc = db.get_incident(iid)
    if not inc:
        return jsonify({"error": "not found"}), 404
    if not inc["postmortem"]:
        return jsonify({"error": "postmortem not ready"}), 404
    return jsonify({"incident_id": iid, "markdown": inc["postmortem"]})


@app.post("/incidents/<int:iid>/approve")
def approve(iid):
    with _decision_lock:
        inc = db.get_incident(iid)
        if not inc:
            return jsonify({"error": "not found"}), 404
        if inc["status"] != "awaiting_approval" or not inc["suspect_sha"]:
            return jsonify({"error": f"cannot approve in status '{inc['status']}'"}), 409
        who = (request.get_json(silent=True) or {}).get("approved_by", "operator")
        db.update_incident(iid, status="rolling_back", approved_by=who, decided_at=db.now())
        db.add_audit(iid, who, "approved_rollback", inc["suspect_sha"][:7])
    threading.Thread(target=rollback_worker, args=(iid,), daemon=True).start()
    return jsonify({"status": "rolling_back"}), 202


@app.post("/incidents/<int:iid>/reject")
def reject(iid):
    with _decision_lock:
        inc = db.get_incident(iid)
        if not inc:
            return jsonify({"error": "not found"}), 404
        if inc["status"] not in ("awaiting_approval", "needs_human"):
            return jsonify({"error": f"cannot reject in status '{inc['status']}'"}), 409
        d = request.get_json(silent=True) or {}
        who, reason = d.get("rejected_by", "operator"), d.get("reason", "not given")
        db.update_incident(iid, status="rejected", reject_reason=reason, decided_at=db.now())
        db.add_audit(iid, who, "rejected_rollback", reason)
    return jsonify({"status": "rejected"})


# ------------------------------------------------------------------ dashboard + demo controls
@app.get("/api/state")
def state():
    return jsonify({"demo": _demo_state(), "incident": _full_incident(db.latest_incident()),
                    "threshold": config.ERROR_THRESHOLD})


@app.post("/demo/deploy_bad")
def deploy_bad():
    return jsonify({"result": control.deploy_bad()})


@app.post("/demo/reset")
def reset():
    control.reset()
    return jsonify({"result": "demo reset to healthy state"})


@app.get("/")
def index():
    return send_from_directory(config.ROOT / "dashboard", "index.html")


def main() -> None:
    db.init()
    control.ensure_started()
    atexit.register(control.demo.stop)
    app.run(host="0.0.0.0", port=config.BACKEND_PORT, threaded=True)


if __name__ == "__main__":
    main()
