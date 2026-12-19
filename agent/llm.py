"""LLM clients with one shared interface:  create(system, messages, tools) -> Anthropic-style response dict.

* AnthropicLLM : real Claude via the Messages API (plain HTTPS, no SDK needed).
* MockLLM      : OFFLINE reasoner used when there is no API key or the API is down. It is a scripted
                 investigator (logs -> metrics -> commits -> diffs), NOT hardcoded to a commit: it extracts
                 the failing key from the logs and checks which commit's diff introduces it.
"""
import json
import re
import time

import requests

import config

API_URL = "https://api.anthropic.com/v1/messages"


class LLMError(Exception):
    pass


class AnthropicLLM:
    label = "anthropic"

    def create(self, system: str, messages: list, tools: list, max_tokens: int = 1500) -> dict:
        payload = {"model": config.ANTHROPIC_MODEL, "max_tokens": max_tokens, "system": system,
                   "messages": messages, "tools": tools}
        headers = {"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        return self._post(payload, headers)

    def text(self, system: str, prompt: str, max_tokens: int = 2000) -> str:
        payload = {"model": config.ANTHROPIC_MODEL, "max_tokens": max_tokens, "system": system,
                   "messages": [{"role": "user", "content": prompt}]}
        headers = {"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        data = self._post(payload, headers)
        return "".join(b.get("text", "") for b in data["content"] if b["type"] == "text")

    @staticmethod
    def _post(payload: dict, headers: dict) -> dict:
        last = None
        for attempt in range(3):
            try:
                r = requests.post(API_URL, json=payload, headers=headers, timeout=60)
                if r.status_code in (429, 500, 502, 503, 529):
                    last = f"HTTP {r.status_code}"
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if not r.ok:
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
                return r.json()
            except requests.RequestException as exc:
                last = str(exc)
                time.sleep(1.5 * (attempt + 1))
        raise LLMError(f"Anthropic API unavailable after retries: {last}")


class MockLLM:
    label = "offline"
    MAX_DIFFS = 6

    # ---- helpers to read the conversation so far (the mock is stateless)
    @staticmethod
    def _history(messages: list) -> list[tuple[str, dict, str]]:
        calls, results = {}, {}
        order = []
        for m in messages:
            if not isinstance(m["content"], list):
                continue
            for b in m["content"]:
                if b.get("type") == "tool_use":
                    calls[b["id"]] = (b["name"], b["input"])
                    order.append(b["id"])
                elif b.get("type") == "tool_result":
                    results[b["tool_use_id"]] = b["content"]
        return [(calls[i][0], calls[i][1], results.get(i, "")) for i in order]

    @staticmethod
    def _call(name: str, args: dict, thought: str, n: int) -> dict:
        return {"stop_reason": "tool_use", "content": [
            {"type": "text", "text": thought},
            {"type": "tool_use", "id": f"offline_{n}", "name": name, "input": args}]}

    def create(self, system: str, messages: list, tools: list, max_tokens: int = 0) -> dict:
        hist = self._history(messages)
        done = [h[0] for h in hist]
        n = len(hist)
        svc = config.SERVICE_NAME
        if "get_logs" not in done:
            return self._call("get_logs", {"service": svc, "minutes": 10},
                              "Starting with the logs to see what is failing.", n)
        if "get_metrics" not in done:
            return self._call("get_metrics", {"service": svc},
                              "Checking current metrics to confirm the scale of the problem.", n)
        if "get_recent_commits" not in done:
            return self._call("get_recent_commits", {"limit": 10},
                              "Listing recent commits to see what changed before the errors began.", n)

        logs = json.loads(next(r for nm, _, r in hist if nm == "get_logs"))
        metrics = json.loads(next(r for nm, _, r in hist if nm == "get_metrics"))
        commits = json.loads(next(r for nm, _, r in hist if nm == "get_recent_commits"))
        top = (logs.get("top_errors") or [None])[0]
        m = re.search(r"(\w+Error): '?([^' ]+)'? at (\w+) \(([\w.]+):(\d+)\)", top["message"]) if top else None

        if not m:
            return self._submit({
                "root_cause": "No dominant error pattern found in recent logs; cause unknown.",
                "evidence": [f"error lines in window: {logs.get('error_lines', 0)}",
                             f"metrics: {json.dumps({k: metrics.get(k) for k in ('error_rate', 'request_count')})}"],
                "confidence": 15, "recommended_action": "Escalate to a human engineer; no rollback proposed.",
                "suspect_commit_sha": "", "uncertainties": ["Logs show no clear exception pattern."]}, n)

        exc_type, key, func, fname, line = m.groups()
        diffs = [(a["sha"], r) for nm, a, r in hist if nm == "get_commit_diff"]
        culprit = None
        for sha, diff in diffs:
            added = [l for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
            if any(key in l for l in added):
                culprit = (sha, diff)
                break
        if culprit is None and len(diffs) < min(len(commits), self.MAX_DIFFS):
            nxt = commits[len(diffs)]
            return self._call("get_commit_diff", {"sha": nxt["sha"]},
                              f"Error is {exc_type} on '{key}' in {func}(). Checking whether commit "
                              f"{nxt['short']} ('{nxt['message']}') touched that code.", n)

        if culprit is None:
            return self._submit({
                "root_cause": f"{exc_type} '{key}' in {func}() but no recent commit introduces it.",
                "evidence": [top["message"]], "confidence": 25,
                "recommended_action": "Escalate to a human; no rollback proposed.",
                "suspect_commit_sha": "", "uncertainties": ["Could not match the error to a commit."]}, n)

        sha, diff = culprit
        c = next(c for c in commits if c["sha"].startswith(sha[:7]) or sha.startswith(c["sha"][:7]))
        added = [l[1:].strip() for l in diff.splitlines() if l.startswith("+") and key in l and not l.startswith("+++")]
        if "propose_rollback" not in done:
            return self._call("propose_rollback", {"sha": c["sha"],
                              "reason": f"introduces the '{key}' dependency that raises {exc_type}"},
                              f"Commit {c['short']} adds code reading '{key}'. Proposing a rollback for human approval.", n)
        evidence = [
            f"{top['count']} identical errors in the last window, first seen {top['first_seen']}: {top['message']}",
            f"Current error rate {metrics.get('error_rate')}% over {metrics.get('request_count')} requests",
            f"Commit {c['short']} by {c['author']} ('{c['message']}') adds: {added[0] if added else key}",
        ]
        return self._submit({
            "root_cause": f"Commit {c['short']} ('{c['message']}') made {func}() require '{key}', "
                          f"raising {exc_type} for every request that does not send it.",
            "evidence": evidence, "confidence": 90,
            "recommended_action": f"Revert commit {c['short']} (human approval required).",
            "suspect_commit_sha": c["sha"],
            "uncertainties": ["Offline reasoner: correlation of error and diff only; no execution of the code."]}, n)

    def _submit(self, args: dict, n: int) -> dict:
        return self._call("submit_diagnosis", args, "Evidence is sufficient. Submitting diagnosis.", n)

    def text(self, system: str, prompt: str, max_tokens: int = 0) -> str:
        raise LLMError("offline mode has no free-text generation")


def get_llm():
    """Pick the LLM according to LLM_MODE / API key availability."""
    if config.LLM_MODE == "mock":
        return MockLLM()
    if config.LLM_MODE == "anthropic" and not config.ANTHROPIC_API_KEY:
        raise LLMError("LLM_MODE=anthropic but ANTHROPIC_API_KEY is not set")
    if config.ANTHROPIC_API_KEY:
        return AnthropicLLM()
    return MockLLM()
