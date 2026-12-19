"""Claude tool definitions (JSON schemas) matching agent/tools.py, plus the final-answer tool."""

TOOL_SCHEMAS = [
    {"name": "get_logs",
     "description": "Fetch recent application logs for a service: a summary of the most common errors "
                    "(with counts and first/last seen) plus up to 100 recent lines.",
     "input_schema": {"type": "object", "properties": {
         "service": {"type": "string"},
         "minutes": {"type": "integer", "description": "Look-back window in minutes (1-120)."},
         "level": {"type": "string", "enum": ["ERROR", "WARN", "INFO"], "description": "Optional level filter."}},
         "required": ["service"]}},
    {"name": "get_metrics",
     "description": "Current error rate (%), average latency and request count for a service, "
                    "and the commit currently deployed.",
     "input_schema": {"type": "object", "properties": {"service": {"type": "string"}}, "required": ["service"]}},
    {"name": "get_recent_commits",
     "description": "List recent commits on the deployed branch, newest first (sha, author, time, message).",
     "input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "get_commit_diff",
     "description": "Show the files changed and the patch for one commit. Use it to check whether a "
                    "commit touches the code that is failing.",
     "input_schema": {"type": "object", "properties": {"sha": {"type": "string"}}, "required": ["sha"]}},
    {"name": "propose_rollback",
     "description": "Propose reverting one commit. This does NOT execute anything; it records a proposal "
                    "that a human must approve.",
     "input_schema": {"type": "object", "properties": {
         "sha": {"type": "string"}, "reason": {"type": "string"}}, "required": ["sha", "reason"]}},
    {"name": "notify",
     "description": "Send a short message to the on-call channel (Slack/console).",
     "input_schema": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}},
    {"name": "submit_diagnosis",
     "description": "FINAL STEP. Submit your structured diagnosis once you have investigated. "
                    "Call this exactly once, after checking logs, metrics and commits.",
     "input_schema": {"type": "object", "properties": {
         "root_cause": {"type": "string", "description": "One or two sentences."},
         "evidence": {"type": "array", "items": {"type": "string"},
                      "description": "Specific log lines, metrics, commit shas or diff lines backing the claim."},
         "confidence": {"type": "integer", "description": "0-100, honest."},
         "recommended_action": {"type": "string"},
         "suspect_commit_sha": {"type": "string", "description": "Full or short sha, or empty if no commit is to blame."},
         "uncertainties": {"type": "array", "items": {"type": "string"},
                           "description": "What you could not verify."}},
         "required": ["root_cause", "evidence", "confidence", "recommended_action"]}},
]
