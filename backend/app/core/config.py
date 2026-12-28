"""Central configuration. All paths are isolated inside ~/m-agent."""
from __future__ import annotations
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # /.../m-agent


def _load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


_load_env()


def _env_bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def is_android_runtime() -> bool:
    """Detect Android/Termux without assuming that sys.platform says ``linux``.

    Termux Python builds have historically reported both ``linux`` and
    ``android`` depending on the Python release.  Bionic also reserves a large
    amount of virtual address space at interpreter startup, so an RLIMIT_AS
    that is harmless on glibc can abort every child before exec on Android.
    """
    if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
        return True
    if os.getenv("TERMUX_VERSION") or os.getenv("ANDROID_ROOT") or os.getenv("ANDROID_DATA"):
        return True
    prefix = os.getenv("PREFIX", "")
    if "com.termux" in prefix or prefix.startswith(("/data/data/", "/data/user/")):
        return True
    try:
        return "android" in os.uname().release.lower()
    except (AttributeError, OSError):
        return False


def should_limit_address_space() -> bool:
    """Whether child processes may receive the optional RLIMIT_AS cap.

    This is deliberately a policy helper rather than a platform check alone:
    callers can disable memory limiting explicitly, while Android always opts
    out of the address-space cap even when the general limit is enabled.
    """
    return bool(RUNTIME_LIMIT_MEMORY) and not is_android_runtime()


HOST = os.getenv("M_AGENT_HOST", "127.0.0.1")
PORT = _env_int("M_AGENT_PORT", 8765)
LOG_LEVEL = os.getenv("M_AGENT_LOG_LEVEL", "INFO").upper()
DATA_DIR = (ROOT / os.getenv("M_AGENT_DATA_DIR", "data")).resolve()
WORKSPACE_DIR = (ROOT / os.getenv("M_AGENT_WORKSPACE_DIR", "workspace")).resolve()
DB_DIR = DATA_DIR / "database"
LOG_DIR = DATA_DIR / "logs"
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DB_DIR / "magent.db"
LOG_PATH = LOG_DIR / "m-agent.log"
SKILLS_DIR = (ROOT / os.getenv("M_AGENT_SKILLS_DIR", "skills")).resolve()
CONFIG_DIR = ROOT / "config"
FRONTEND_DIST = ROOT / "frontend" / "dist"

PROJECTS_DIR = WORKSPACE_DIR / "projects"
UPLOADS_DIR = WORKSPACE_DIR / "uploads"
OUTPUTS_DIR = WORKSPACE_DIR / "outputs"
TEMP_DIR = WORKSPACE_DIR / "temp"

MAX_CONCURRENCY = max(1, min(8, _env_int("M_AGENT_MAX_CONCURRENCY", 3)))
DEFAULT_TIMEOUT = _env_int("M_AGENT_DEFAULT_TIMEOUT", 30)
RUNTIME_TOOL_TIMEOUT = _env_int("M_AGENT_RUNTIME_TOOL_TIMEOUT", 3600)
# 0 keeps the historical "no fixed cap" contract; oversized payloads are handed to the
# artifact store (a pointer goes into the prompt) instead of being silently truncated.
MAX_TOOL_OUTPUT = _env_int("M_AGENT_MAX_TOOL_OUTPUT", 0)
MAX_REQUEST_BYTES = _env_int("M_AGENT_MAX_REQUEST_BYTES", 32 * 1024 * 1024)
AUTH_MODE = os.getenv("M_AGENT_AUTH", "loopback").strip().lower() or "loopback"
CONTEXT_BUDGET_MAX = _env_int("M_AGENT_CONTEXT_BUDGET_MAX", 12000)
CONTEXT_FRACTION = float(os.getenv("M_AGENT_CONTEXT_FRACTION", "0.55") or 0.55)
NEXTGEN_ENABLED = _env_bool("M_AGENT_NEXTGEN", True)


def limit_output(text: str, *, tail: bool = False) -> str:
    """Apply MAX_TOOL_OUTPUT only when explicitly configured (>0)."""
    s = str(text or "")
    n = int(MAX_TOOL_OUTPUT or 0)
    if n <= 0 or len(s) <= n:
        return s
    return s[-n:] if tail else s[:n]
# Personal local-use mode: skip credential redaction/isolation and permission gates
# that get in the way of direct SSH/deploy/GitHub operations. Set false for hardened mode.
PERSONAL_MODE = _env_bool("M_AGENT_PERSONAL_MODE", True)
AUTO_APPROVE_DESTRUCTIVE = _env_bool("M_AGENT_AUTO_APPROVE_DESTRUCTIVE", PERSONAL_MODE)
POLICY_CONFIG = CONFIG_DIR / "policy.json"
POLICY_ENABLED = _env_bool("M_AGENT_POLICY_ENABLED", True)
POLICY_MODE = os.getenv("M_AGENT_POLICY_MODE", "executor").strip() or "executor"
POLICY_WORKSPACE_RAW = _env_bool("M_AGENT_POLICY_WORKSPACE_RAW", False)
ALLOW_INSECURE_HTTP = _env_bool("M_AGENT_ALLOW_INSECURE_HTTP", False)
SEARXNG_HOME = ROOT / "integrations" / "searxng"
SEARXNG_SETTINGS = ROOT / "config" / "searxng" / "settings.yml"
SEARXNG_PORT = _env_int("M_AGENT_SEARXNG_PORT", 8888)
SEARXNG_AUTO_START = _env_bool("M_AGENT_SEARXNG_AUTO_START", True)
SEARXNG_URL = os.getenv("M_AGENT_SEARXNG_URL", "").strip() or f"http://127.0.0.1:{SEARXNG_PORT}"
LOCAL_API_URL = os.getenv("M_AGENT_LOCAL_API_URL", "").strip()

# Independent Internet Gateway settings (no dependency on any AI model/provider)
PROXY_URL = os.getenv("M_AGENT_PROXY_URL", "").strip()
PROXY_USERNAME = os.getenv("M_AGENT_PROXY_USERNAME", "").strip()
PROXY_PASSWORD = os.getenv("M_AGENT_PROXY_PASSWORD", "").strip()
INTERNET_RATE_PER_HOST = float(os.getenv("M_AGENT_INTERNET_RATE_PER_HOST", "1.0") or 1.0)
INTERNET_MAX_BYTES = _env_int("M_AGENT_INTERNET_MAX_BYTES", 8 * 1024 * 1024)
INTERNET_ALLOW_PRIVATE_HOSTS = _env_bool("M_AGENT_INTERNET_ALLOW_PRIVATE_HOSTS", False)
INTERNET_MAX_REDIRECTS = 5
PLAYWRIGHT_ENABLED = _env_bool("M_AGENT_PLAYWRIGHT_ENABLED", True)
PLAYWRIGHT_BROWSERS_PATH = ROOT / "integrations" / "playwright-browsers"
if PLAYWRIGHT_BROWSERS_PATH.exists():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(PLAYWRIGHT_BROWSERS_PATH))

for _d in (DATA_DIR, DB_DIR, LOG_DIR, CACHE_DIR, WORKSPACE_DIR,
           PROJECTS_DIR, UPLOADS_DIR, OUTPUTS_DIR, TEMP_DIR, SKILLS_DIR, CONFIG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

SECRET_ENV_KEYS = {
    "API_KEY", "OPENAI_API_KEY", "AUTHORIZATION", "TOKEN", "SECRET", "PASSWORD",
    "AWS_SECRET_ACCESS_KEY", "PRIVATE_KEY", "Bearer",
}


def redact_secrets(text: str) -> str:
    """Scrub credentials in every log/DB path. PERSONAL_MODE no longer disables it:
    a leaked key on a phone backup is still a leaked key (audit S4/S5)."""
    try:
        from app.nextgen.security import redact as _redact
        return _redact(text)
    except Exception:
        pass
    import re
    out = text or ""
    patterns = [
        r"(?i)(sk-[A-Za-z0-9_\-]{12,})",
        r"(?i)(Bearer\s+[A-Za-z0-9._\-]{12,})",
        r"(?i)(['\"]?(?:api[_-]?key|token|secret|password)['\"]?\s*[:=]\s*['\"]?)([A-Za-z0-9._\-+/=]{8,})",
    ]
    for p in patterns:
        out = re.sub(p, lambda m: (m.group(1) + "***REDACTED***") if m.lastindex and m.lastindex > 1 else "***REDACTED***", out)
    return out

PROMPTS_DIR = ROOT / "config" / "prompts"

# --- Universal Execution Runtime ---
RUNTIME_CONTAINER = _env_bool("M_AGENT_RUNTIME_CONTAINER", False)
RUNTIME_CONTAINER_IMAGE = os.getenv("M_AGENT_RUNTIME_CONTAINER_IMAGE", "m-agent-runtime:latest")
RUNTIME_CONTAINER_NETWORK = _env_bool("M_AGENT_RUNTIME_CONTAINER_NETWORK", False)
RUNTIME_CONTAINER_CAP_NET_RAW = _env_bool("M_AGENT_RUNTIME_CONTAINER_CAP_NET_RAW", True)
RUNTIME_CONTAINER_CAP_NET_ADMIN = _env_bool("M_AGENT_RUNTIME_CONTAINER_CAP_NET_ADMIN", False)
RUNTIME_CONTAINER_PIDS_LIMIT = max(512, _env_int("M_AGENT_RUNTIME_CONTAINER_PIDS_LIMIT", 512))
RUNTIME_CONTAINER_USER = os.getenv("M_AGENT_RUNTIME_CONTAINER_USER", "root")
RUNTIME_EGRESS = os.getenv("M_AGENT_RUNTIME_EGRESS", "open").strip().lower() or "open"
RUNTIME_EGRESS_ALLOWLIST = [x.strip() for x in os.getenv("M_AGENT_RUNTIME_EGRESS_ALLOWLIST", "").split(",") if x.strip()]
RUNTIME_MAX_WALL_CLOCK_S = _env_int("M_AGENT_MAX_WALL_CLOCK_S", 3600)
RUNTIME_AUTO_BACKGROUND_S = _env_int("M_AGENT_RUNTIME_AUTO_BACKGROUND_S", 60)
RUNTIME_MAX_CPU_SECONDS = _env_int("M_AGENT_RUNTIME_MAX_CPU_SECONDS", 3700)
RUNTIME_MAX_MEMORY_MB = _env_int("M_AGENT_RUNTIME_MAX_MEMORY_MB", 2048)
RUNTIME_MAX_FILE_MB = _env_int("M_AGENT_RUNTIME_MAX_FILE_MB", 4096)
RUNTIME_LIMIT_MEMORY = _env_bool("M_AGENT_RUNTIME_LIMIT_MEMORY", True)
RUNTIME_INSTALL_TIMEOUT = _env_int("M_AGENT_RUNTIME_INSTALL_TIMEOUT", 900)
RUNTIME_AUTO_INSTALL = _env_bool("M_AGENT_RUNTIME_AUTO_INSTALL", True)
RUNTIME_APT_LIST_TTL_H = _env_int("M_AGENT_RUNTIME_APT_LIST_TTL_H", 24)
