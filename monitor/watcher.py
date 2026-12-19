"""Polls the service's /metrics; after N consecutive breaches it raises an alert to the backend."""
import time

import requests

import config


def check() -> float | None:
    """Return the current error rate %, 100 if unreachable, None if there is too little traffic to judge."""
    try:
        m = requests.get(f"{config.DEMO_URL}/metrics", timeout=2).json()
    except (requests.RequestException, ValueError):
        return 100.0
    return m["error_rate"] if m["request_count"] >= config.MIN_REQUESTS else None


def main() -> None:
    print(f"[watcher] {config.DEMO_URL}/metrics every {config.WATCH_INTERVAL}s, "
          f"alert if error_rate > {config.ERROR_THRESHOLD}% x{config.CONSECUTIVE_BREACHES}", flush=True)
    breaches, alerted = 0, False
    while True:
        rate = check()
        if rate is not None:
            if rate > config.ERROR_THRESHOLD:
                breaches += 1
                print(f"[watcher] breach {breaches}/{config.CONSECUTIVE_BREACHES}: error_rate={rate}%", flush=True)
                if breaches >= config.CONSECUTIVE_BREACHES and not alerted:
                    try:
                        r = requests.post(f"{config.BACKEND_URL}/alerts", timeout=5, json={
                            "service": config.SERVICE_NAME, "error_rate": rate, "source": "watcher",
                            "timestamp": time.time()})
                        print(f"[watcher] ALERT sent -> {r.json()}", flush=True)
                        alerted = True
                    except requests.RequestException as exc:
                        print(f"[watcher] could not reach backend: {exc}", flush=True)
            else:
                breaches, alerted = 0, False  # healthy again: re-arm
        time.sleep(config.WATCH_INTERVAL)


if __name__ == "__main__":
    main()
