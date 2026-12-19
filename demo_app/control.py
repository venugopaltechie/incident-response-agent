"""Builds the demo service's git repo (with a planted bad commit) and manages its process.

Repo layout after reset:
  main     : commit 1 (initial) -> commit 2 (logging improvement)        <- healthy, "production"
  release  : main + commit 3 (BAD: multi-currency checkout) + commit 4 (harmless pagination)
"Deploying the bad release" = fast-forwarding main to release and restarting the service.
"""
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

import config

# ------------------------------------------------------------------ app source
V1 = '''"""Payments demo service (the production system the incident agent protects)."""
import json
import os
import random
import time
import traceback
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, request

APP_VERSION = "1.0.0"
SERVICE = "payments"
LOG_PATH = Path(os.getenv("DEMO_LOG_PATH", Path(__file__).parent / "logs" / "app.log"))
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
WINDOW = deque(maxlen=50)  # (is_error, latency_ms) of the last 50 requests
ORDERS = []
PRICES = {"sku-1": 19.99, "sku-2": 5.5, "sku-3": 120.0}


def log(level, endpoint, status, message):
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level,
           "service": SERVICE, "endpoint": endpoint, "status": status, "message": message}
    with LOG_PATH.open("a") as fh:
        fh.write(json.dumps(rec) + "\\n")


@app.before_request
def _start_timer():
    request._t0 = time.perf_counter()
    time.sleep(random.uniform(0.005, 0.03))  # pretend to do real work


@app.after_request
def _record(resp):
    if request.path != "/metrics":
        ms = (time.perf_counter() - request._t0) * 1000
        WINDOW.append((resp.status_code >= 500, ms))
    return resp


@app.route("/checkout", methods=["POST"])
def checkout():
    try:
        payload = request.get_json(force=True)
        items = payload["items"]
        total = sum(i["qty"] * PRICES[i["sku"]] for i in items)
        order = {"id": len(ORDERS) + 1, "total": round(total, 2), "currency": "USD"}
        ORDERS.append(order)
        log("INFO", "/checkout", 200, f"order {order['id']} created total={order['total']}")
        return jsonify(order), 200
    except Exception as exc:  # noqa: BLE001
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        log("ERROR", "/checkout", 500,
            f"{type(exc).__name__}: {exc} at {frame.name} ({Path(frame.filename).name}:{frame.lineno})")
        return jsonify({"error": "internal error"}), 500


@app.route("/health")
def health():
    return jsonify({"status": "ok", "version": APP_VERSION})


@app.route("/orders")
def orders():
    log("INFO", "/orders", 200, f"listed {len(ORDERS[-20:])} orders")
    return jsonify(ORDERS[-20:])


@app.route("/metrics")
def metrics():
    n = len(WINDOW)
    errors = sum(1 for e, _ in WINDOW if e)
    return jsonify({
        "service": SERVICE, "version": APP_VERSION, "request_count": n,
        "error_rate": round(100 * errors / n, 1) if n else 0.0,
        "avg_latency_ms": round(sum(ms for _, ms in WINDOW) / n, 1) if n else 0.0,
    })


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("DEMO_PORT", "5001")), threaded=True)
'''


def _sub(text: str, old: str, new: str) -> str:
    assert old in text, f"patch target missing: {old[:40]!r}"
    return text.replace(old, new, 1)


# commit 2: harmless -> richer logs
V2 = _sub(V1, 'APP_VERSION = "1.0.0"', 'APP_VERSION = "1.0.1"')
V2 = _sub(V2, '"service": SERVICE, "endpoint": endpoint, "status": status, "message": message}',
          '"service": SERVICE, "version": APP_VERSION, "endpoint": endpoint, "status": status,\n'
          '           "message": message}')

# commit 3: BAD -> checkout now requires a "currency" key that many clients don't send yet
V3 = _sub(V2, 'PRICES = {"sku-1": 19.99, "sku-2": 5.5, "sku-3": 120.0}',
          'PRICES = {"sku-1": 19.99, "sku-2": 5.5, "sku-3": 120.0}\nCURRENCY_RATES = {"USD": 1.0, "EUR": 0.92, "INR": 83.0}')
V3 = _sub(V3, '        total = sum(i["qty"] * PRICES[i["sku"]] for i in items)\n'
              '        order = {"id": len(ORDERS) + 1, "total": round(total, 2), "currency": "USD"}',
          '        currency = payload["currency"]\n'
          '        total = sum(i["qty"] * PRICES[i["sku"]] for i in items) * CURRENCY_RATES[currency]\n'
          '        order = {"id": len(ORDERS) + 1, "total": round(total, 2), "currency": currency}')
V3 = _sub(V3, 'APP_VERSION = "1.0.1"', 'APP_VERSION = "1.1.0"')

# commit 4: harmless -> pagination on /orders
V4 = _sub(V3, '    log("INFO", "/orders", 200, f"listed {len(ORDERS[-20:])} orders")\n    return jsonify(ORDERS[-20:])',
          '    page = int(request.args.get("page", 1))\n'
          '    chunk = ORDERS[(page - 1) * 20: page * 20]\n'
          '    log("INFO", "/orders", 200, f"listed {len(chunk)} orders (page {page})")\n'
          '    return jsonify(chunk)')

COMMITS = [
    ("main", V1, "Initial payments service", "Asha Rao", timedelta(hours=6)),
    ("main", V2, "Improve structured logging (add version field)", "Asha Rao", timedelta(hours=4)),
    ("release", V3, "Add multi-currency support to checkout", "Dev Patel", timedelta(minutes=35)),
    ("release", V4, "Add pagination to /orders endpoint", "Meera Iyer", timedelta(minutes=20)),
]


# ------------------------------------------------------------------ git helpers
def git(*args: str, env: dict | None = None) -> tuple[int, str]:
    p = subprocess.run(["git", *args], cwd=config.DEMO_REPO, capture_output=True, text=True,
                       env={**os.environ, **(env or {})}, timeout=30)
    return p.returncode, (p.stdout + p.stderr).strip()


def build_repo() -> None:
    """(Re)create the demo repo from scratch."""
    if config.DEMO_REPO.exists():
        shutil.rmtree(config.DEMO_REPO)
    config.DEMO_REPO.mkdir(parents=True)
    git("init", "-b", "main")
    git("config", "user.name", "Incident Agent Demo")
    git("config", "user.email", "demo@example.com")
    (config.DEMO_REPO / ".gitignore").write_text("__pycache__/\n*.pyc\nlogs/\n")
    now = datetime.now(timezone.utc)
    for i, (branch, source, message, author, age) in enumerate(COMMITS):
        if branch == "release":
            if i == 2:
                git("checkout", "-b", "release")
        (config.DEMO_REPO / "app.py").write_text(source)
        when = (now - age).isoformat(timespec="seconds")
        env = {"GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": f"{author.split()[0].lower()}@example.com",
               "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": f"{author.split()[0].lower()}@example.com",
               "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        git("add", "-A")
        rc, out = git("commit", "-m", message, env=env)
        assert rc == 0, out
    git("checkout", "main")  # production starts on the healthy commit


def head_info() -> dict:
    rc, out = git("log", "-1", "--format=%h|%s")
    if rc != 0:
        return {"sha": "", "message": ""}
    sha, _, msg = out.partition("|")
    return {"sha": sha, "message": msg}


def deploy_bad() -> str:
    rc, out = git("merge", "--ff-only", "release")
    demo.restart()
    return out if rc == 0 else f"merge failed: {out}"


def revert(sha: str) -> tuple[bool, str]:
    """git revert a commit on main. Only ever called after human approval (see backend.server)."""
    rc, out = git("revert", "--no-edit", sha)
    if rc != 0:
        git("revert", "--abort")
        return False, out
    return True, out


# ------------------------------------------------------------------ process
class DemoProcess:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        with self.lock:
            if self.running():
                return
            env = {**os.environ, "DEMO_PORT": str(config.DEMO_PORT), "DEMO_LOG_PATH": str(config.APP_LOG)}
            config.APP_LOG.parent.mkdir(parents=True, exist_ok=True)
            out = open(config.RUNTIME / "logs" / "demo_app.out", "a")
            self.proc = subprocess.Popen([sys.executable, str(config.DEMO_REPO / "app.py")],
                                         cwd=config.DEMO_REPO, env=env, stdout=out, stderr=out)
        self.wait_healthy()

    def stop(self) -> None:
        with self.lock:
            if self.running():
                self.proc.terminate()
                try:
                    self.proc.wait(5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None

    def restart(self) -> None:
        self.stop()
        self.start()

    @staticmethod
    def wait_healthy(timeout: float = 15) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            try:
                if requests.get(f"{config.DEMO_URL}/health", timeout=1).ok:
                    return True
            except requests.RequestException:
                time.sleep(0.2)
        return False


demo = DemoProcess()


def ensure_started() -> None:
    if not (config.DEMO_REPO / ".git").exists():
        build_repo()
    demo.start()


def reset() -> None:
    demo.stop()
    build_repo()
    config.APP_LOG.write_text("")
    demo.start()


if __name__ == "__main__":  # python -m demo_app.control reset | deploy_bad
    cmd = sys.argv[1] if len(sys.argv) > 1 else "reset"
    if cmd == "reset":
        build_repo()
        print("demo repo rebuilt at", config.DEMO_REPO)
    elif cmd == "deploy_bad":
        print(git("merge", "--ff-only", "release")[1])
