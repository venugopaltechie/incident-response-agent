"""Central configuration. Everything is overridable via environment variables or a .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_env() -> None:
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, val = line.split("=", 1)
                os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_env()

# --- paths (all generated data lives in runtime/, safe to delete) ---
RUNTIME = Path(os.getenv("RUNTIME_DIR", ROOT / "runtime"))
DEMO_REPO = RUNTIME / "demo_repo"          # git repo of the demo service
APP_LOG = RUNTIME / "logs" / "app.log"     # structured log written by the demo service
DB_PATH = RUNTIME / "incidents.db"
(RUNTIME / "logs").mkdir(parents=True, exist_ok=True)

# --- services ---
SERVICE_NAME = "payments"
DEMO_PORT = int(os.getenv("DEMO_PORT", "5001"))
BACKEND_PORT = int(os.getenv("BACKEND_PORT", "8000"))
DEMO_URL = f"http://127.0.0.1:{DEMO_PORT}"
BACKEND_URL = f"http://127.0.0.1:{BACKEND_PORT}"

# --- monitoring ---
ERROR_THRESHOLD = float(os.getenv("ERROR_THRESHOLD", "20"))   # percent
WATCH_INTERVAL = float(os.getenv("WATCH_INTERVAL", "5"))      # seconds
CONSECUTIVE_BREACHES = int(os.getenv("CONSECUTIVE_BREACHES", "3"))
MIN_REQUESTS = int(os.getenv("MIN_REQUESTS", "20"))
VERIFY_SECONDS = int(os.getenv("VERIFY_SECONDS", "15"))

# --- LLM ---
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
LLM_MODE = os.getenv("LLM_MODE", "auto")
MAX_AGENT_ITERATIONS = int(os.getenv("MAX_AGENT_ITERATIONS", "10"))
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")
