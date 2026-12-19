"""Starts the whole stack: backend (+ demo service), traffic generator, watcher. Ctrl-C stops everything."""
import subprocess
import sys
import time

import requests

import config


def start_stack() -> list[subprocess.Popen]:
    logs = config.RUNTIME / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    procs = []

    def spawn(name: str, *args: str) -> subprocess.Popen:
        out = open(logs / f"{name}.out", "w")
        p = subprocess.Popen([sys.executable, *args], cwd=config.ROOT, stdout=out, stderr=subprocess.STDOUT)
        procs.append(p)
        return p

    spawn("backend", "-m", "backend.server")
    for _ in range(60):
        try:
            if requests.get(f"{config.BACKEND_URL}/api/state", timeout=1).ok:
                break
        except requests.RequestException:
            time.sleep(0.5)
    else:
        stop_stack(procs)
        raise SystemExit("backend failed to start; see runtime/logs/backend.out")
    spawn("traffic", "-m", "demo_app.traffic")
    spawn("watcher", "-m", "monitor.watcher")
    return procs


def stop_stack(procs: list[subprocess.Popen]) -> None:
    for p in reversed(procs):
        p.terminate()
    for p in procs:
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()


if __name__ == "__main__":
    stack = start_stack()
    print(f"\n  Dashboard:  {config.BACKEND_URL}\n  Logs:       {config.RUNTIME / 'logs'}\n  Ctrl-C to stop.\n")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop_stack(stack)
