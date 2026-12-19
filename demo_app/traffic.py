"""Steady synthetic traffic against the demo service (~8 req/s).
Half of the checkout clients do NOT send a "currency" field - that's what the bad commit chokes on."""
import random
import time

import requests

import config

SKUS = ["sku-1", "sku-2", "sku-3"]


def one_request() -> None:
    r = random.random()
    try:
        if r < 0.70:
            body = {"items": [{"sku": random.choice(SKUS), "qty": random.randint(1, 3)}]}
            if random.random() < 0.5:
                body["currency"] = random.choice(["USD", "EUR", "INR"])
            requests.post(f"{config.DEMO_URL}/checkout", json=body, timeout=3)
        elif r < 0.90:
            requests.get(f"{config.DEMO_URL}/orders", timeout=3)
        else:
            requests.get(f"{config.DEMO_URL}/health", timeout=3)
    except requests.RequestException:
        pass  # service restarting; just keep going


if __name__ == "__main__":
    print(f"traffic -> {config.DEMO_URL}")
    while True:
        one_request()
        time.sleep(0.12)
