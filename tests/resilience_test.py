"""Resilience test: (a) Claude API unreachable -> agent falls back to offline reasoner, (b) human rejects rollback.
Usage: python tests/resilience_test.py"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update({"RUNTIME_DIR": tempfile.mkdtemp(prefix="ira_res_"), "BACKEND_PORT": "18100", "DEMO_PORT": "15101",
                   "LLM_MODE": "anthropic", "ANTHROPIC_API_KEY": "sk-invalid-for-test",
                   "WATCH_INTERVAL": "1", "VERIFY_SECONDS": "6"})

import requests  # noqa: E402

import config  # noqa: E402
import run_all  # noqa: E402

B = config.BACKEND_URL


def wait_for(fn, timeout, desc):
    end = time.time() + timeout
    while time.time() < end:
        if v := fn():
            return v
        time.sleep(0.5)
    raise AssertionError(f"timeout: {desc}")


def main():
    stack = run_all.start_stack()
    try:
        assert requests.get(f"{B}/").status_code == 200, "dashboard must be served"
        wait_for(lambda: requests.get(f"{B}/api/state").json()["demo"]["metrics"]["request_count"] >= 20, 30, "traffic")
        requests.post(f"{B}/demo/deploy_bad", timeout=30)
        inc = wait_for(lambda: (i := requests.get(f"{B}/api/state").json()["incident"]) and
                       i["status"] in ("awaiting_approval", "needs_human") and i, 90, "diagnosis via fallback")
        assert inc["llm_mode"] == "offline (fallback)", inc["llm_mode"]
        assert any(s["kind"] == "system" and "offline reasoner" in s["output"] for s in inc["steps"])
        print("ok  API failure -> fallback to offline reasoner, diagnosis:", inc["status"])

        r = requests.post(f"{B}/incidents/{inc['id']}/reject", json={"reason": "want a second opinion"})
        assert r.status_code == 200
        st = requests.get(f"{B}/incidents/{inc['id']}").json()
        assert st["status"] == "rejected" and st["resolved_at"] is None
        assert requests.post(f"{B}/incidents/{inc['id']}/approve").status_code == 409, "approve after reject must fail"
        head = requests.get(f"{B}/api/state").json()["demo"]["head"]["message"]
        assert "Revert" not in head, "nothing may be reverted without approval"
        print("ok  rejected rollback: nothing reverted, approve-after-reject refused")
        print("\nRESILIENCE CHECKS PASSED")
    finally:
        run_all.stop_stack(stack)


if __name__ == "__main__":
    main()
