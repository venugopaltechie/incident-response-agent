"""End-to-end test: healthy -> bad deploy -> alert -> diagnosis -> approval -> rollback -> postmortem.
Runs the whole stack on separate ports with a throwaway runtime dir. Usage: python tests/e2e_test.py"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
tmp = tempfile.mkdtemp(prefix="ira_e2e_")
os.environ.update({"RUNTIME_DIR": tmp, "BACKEND_PORT": "18000", "DEMO_PORT": "15001", "LLM_MODE": os.getenv("LLM_MODE", "mock"),
                   "WATCH_INTERVAL": "1", "VERIFY_SECONDS": "8", "ANTHROPIC_API_KEY": os.getenv("ANTHROPIC_API_KEY", "")
                   if os.getenv("LLM_MODE") == "anthropic" else ""})

import requests  # noqa: E402

import config  # noqa: E402
import run_all  # noqa: E402

B = config.BACKEND_URL


def wait_for(fn, timeout, desc):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.5)
    raise AssertionError(f"timeout waiting for: {desc}")


def state():
    return requests.get(f"{B}/api/state", timeout=5).json()


def main():
    stack = run_all.start_stack()
    try:
        print("1. healthy baseline")
        wait_for(lambda: state()["demo"]["up"] and state()["demo"]["metrics"]["request_count"] >= 20, 30, "traffic")
        s = state()
        assert s["demo"]["metrics"]["error_rate"] < 5, s
        assert s["incident"] is None, "no incident expected while healthy"
        print(f"   ok  error_rate={s['demo']['metrics']['error_rate']}% head={s['demo']['head']['message']!r}")

        print("2. deploy the bad release")
        requests.post(f"{B}/demo/deploy_bad", timeout=30)
        t0 = time.time()
        inc = wait_for(lambda: state()["incident"], 60, "watcher alert -> incident")
        print(f"   ok  incident #{inc['id']} opened by '{inc['source']}' {time.time() - t0:.0f}s after deploy")

        print("3. agent diagnosis")
        inc = wait_for(lambda: (i := state()["incident"]) and i["status"] in ("awaiting_approval", "needs_human") and i, 60, "diagnosis")
        assert inc["status"] == "awaiting_approval", inc["status"]
        assert "multi-currency" in inc["root_cause"].lower() or "currency" in inc["root_cause"].lower(), inc["root_cause"]
        tools_used = [s["tool"] for s in inc["steps"] if s["kind"] == "tool"]
        assert {"get_logs", "get_metrics", "get_recent_commits", "get_commit_diff"} <= set(tools_used), tools_used
        print(f"   ok  root cause: {inc['root_cause']}")
        print(f"       confidence {inc['confidence']}%, tools: {tools_used}")

        print("4. safety checks")
        assert requests.post(f"{B}/incidents/999/approve").status_code == 404
        rej = requests.post(f"{B}/incidents/{inc['id']}/approve", json={"approved_by": "tester"})
        assert rej.status_code == 202, rej.text
        again = requests.post(f"{B}/incidents/{inc['id']}/approve", json={"approved_by": "tester"})
        assert again.status_code == 409, "double approval must be refused"
        print("   ok  double approval refused (409)")

        print("5. rollback + verification")
        inc = wait_for(lambda: (i := state()["incident"]) and i["status"] in ("resolved", "failed") and i, 90, "resolution")
        assert inc["status"] == "resolved", f"status={inc['status']} output={inc['rollback_output']}"
        assert inc["approved_by"] == "tester"
        m = state()["demo"]["metrics"]
        print(f"   ok  resolved, post-rollback error_rate={inc['post_error_rate']}%, HEAD={state()['demo']['head']['message']!r}")

        print("6. postmortem + audit trail")
        pm = wait_for(lambda: (r := requests.get(f"{B}/incidents/{inc['id']}/postmortem")).ok and r.json()["markdown"], 30, "postmortem")
        assert inc["suspect_sha"][:7] in pm and "Root Cause" in pm
        actions = [a["action"] for a in state()["incident"]["audit"]]
        assert "approved_rollback" in actions and "git_revert" in actions, actions
        print(f"   ok  postmortem {len(pm)} chars, audit: {actions}")

        print("7. no re-alert after recovery")
        time.sleep(5)
        assert requests.get(f"{B}/incidents").json()[0]["id"] == inc["id"] and len(requests.get(f"{B}/incidents").json()) == 1
        print("   ok")
        print("\nALL E2E CHECKS PASSED")
    finally:
        run_all.stop_stack(stack)


if __name__ == "__main__":
    main()
