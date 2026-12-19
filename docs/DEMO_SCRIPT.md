# 3-Minute Demo Script

**Setup (before judges):** `python run_all.py`, open http://localhost:8000, click **Reset demo**, projector on full screen.

| Time | Action | Say |
|---|---|---|
| 0:00 | Show healthy dashboard | "This is our payments service. Green, 0% errors, running commit 'Improve structured logging'." |
| 0:20 | Slide: the problem | "Average time to diagnose a production incident is 30+ minutes, and the on-call engineer is often asleep. Every minute of checkout downtime costs revenue." |
| 0:40 | Click **Deploy bad release** | "A developer ships 'Add multi-currency support', plus an unrelated pagination change. Half of our clients don't send `currency` yet." |
| 0:55 | Error rate turns red; watcher alerts (~10-15 s) | "Our watcher saw three consecutive breaches and paged the agent." *(If slow, click Simulate alert.)* |
| 1:10 | Agent reasoning appears live | "It starts with logs, sees `KeyError: 'currency'` in `checkout`, checks metrics, lists commits, then reads diffs. It rules out the pagination commit first, then finds the commit that makes `currency` mandatory." Expand one tool result. |
| 1:45 | Diagnosis card + Approval panel | "Root cause, evidence, confidence, and what it is **not** sure about. It cannot fix anything itself. It proposed a rollback and is waiting for me." |
| 2:00 | Click **Approve rollback** | "Revert, restart, smoke test, live metrics check." Health turns green. |
| 2:20 | Banner: resolved in mm:ss | "Alert to verified fix in under a minute, versus 30+ minutes manually." |
| 2:30 | **Postmortem** tab, then **Audit log** tab | "Blameless postmortem written from recorded facts only, and a full audit trail of who approved what." |
| 2:50 | Close | "Detect, diagnose, fix with a human in control, and learn." |

## Backup plan (60 s)
- Watcher slow: click **Simulate alert**.
- Claude API slow or down: the agent auto-falls back to offline mode and the demo still works (chip shows `offline (fallback)`).
- Anything breaks: **Reset demo**, then repeat from "Deploy bad release". Or show a screen recording.

## Likely judge questions
1. **"What stops the agent from breaking production?"** It has no write tools. It can only record a proposal; rollback runs in the backend only after a human approval, and approval is checked server-side. Double-approvals and approve-after-reject are refused (tested).
2. **"Is the answer hardcoded?"** No. The agent reads the real log error, then reads real diffs and rules commits in or out. Change the bug and it still reasons from the evidence. Low-confidence cases escalate to a human instead of guessing.
3. **"How does this work on a real system?"** Swap the tool implementations: `get_logs` to Datadog/CloudWatch/Loki, `get_metrics` to Prometheus, commits to the GitHub API, rollback to your deploy tool (Argo, GitHub Actions). The loop, safety model and dashboard stay the same.
4. **"What if the LLM is wrong?"** Confidence and uncertainties are shown, a human approves, and recovery is verified by smoke test plus metrics. If verification fails the incident is marked failed and escalated.
