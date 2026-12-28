"""URL validation, key obfuscation at rest, permission policy."""
from __future__ import annotations
import base64, hashlib, ipaddress, json, os, re
from urllib.parse import urlparse
from app.core import config
from app.core.config import redact_secrets

_OBFUSCATION_SALT = "m-agent-local-key-v1"


def obfuscate_key(key: str) -> str:
    """Encrypt a provider secret at rest (Fernet). Name kept for API compatibility.

    Legacy `base64(salt+key)` values are still decryptable so existing providers
    keep working; `migrate_provider_keys()` upgrades them in place.
    """
    if not key:
        return ""
    try:
        from app.nextgen.security import box
        return box.encrypt(key)
    except Exception:
        raw = (_OBFUSCATION_SALT + key).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii")


def deobfuscate_key(stored: str | None) -> str:
    if not stored:
        return ""
    try:
        from app.nextgen.security import box
        return box.decrypt(stored)
    except Exception:
        pass
    try:
        raw = base64.urlsafe_b64decode(stored.encode("ascii")).decode("utf-8")
        return raw[len(_OBFUSCATION_SALT):] if raw.startswith(_OBFUSCATION_SALT) else ""
    except Exception:
        return ""


def mask_key(key: str) -> str:
    if not key:
        return "None"
    if len(key) <= 8:
        return "••••"
    return key[:3] + "••••" + key[-3:]


def key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def validate_base_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Base URL must start with http:// or https://")
    if not parsed.netloc:
        raise ValueError("Base URL has no host")
    if parsed.username or parsed.password:
        raise ValueError("Credentials must not be embedded in the Base URL")
    host = (parsed.hostname or "").lower()
    is_local = host in {"127.0.0.1", "localhost", "::1", "0.0.0.0"} or host.endswith(".local")
    try:
        ip = ipaddress.ip_address(host)
        is_local = is_local or ip.is_loopback or ip.is_private
    except ValueError:
        pass
    if parsed.scheme == "http" and not is_local and not config.ALLOW_INSECURE_HTTP:
        raise ValueError("Plain HTTP is blocked for non-local hosts (set M_AGENT_ALLOW_INSECURE_HTTP=true to override)")
    return url


def is_destructive_command(command: str) -> bool:
    c = (command or "").strip()
    patterns = [
        r"(?i)\brm\s+.*(-rf|-fr|--recursive|--force)",
        r"(?i)\brmdir\b", r"(?i)\bmkfs\b", r"(?i)\bdd\s+if=",
        r"(?i)\b(shutdown|reboot|poweroff|halt)\b",
        r"(?i)\bchmod\s+-R\b", r"(?i)\bchown\s+-R\b",
        r"(?i)>\s*/dev/sd", r"(?i)\bkillall\b", r"(?i)\bpkill\s+-9",
        r"(?i)\bcurl\b.*\|\s*(ba)?sh", r"(?i)\bwget\b.*\|\s*(ba)?sh",
    ]
    return any(re.search(p, c) for p in patterns)


PERMISSION_LEVELS = ["read", "write", "execute", "network", "external_service", "destructive"]


def get_permissions() -> dict:
    import sqlite3
    from app.core.config import DB_PATH
    defaults = {
        "read": True, "write": True, "execute": True, "network": True,
        "external_service": True, "destructive": False,
        "auto_approve_destructive": config.AUTO_APPROVE_DESTRUCTIVE,
        "unrelated_project_access": False,
        "expose_api_keys": False,
    }
    try:
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("SELECT value FROM settings WHERE key='permissions'").fetchone()
            if row:
                defaults.update(json.loads(row[0]))
    except Exception:
        pass
    return defaults


def check_permission(level: str, *, authorized_destructive: bool = False) -> tuple[bool, str]:
    """Backwards-compatible adapter; the single real gate lives in runtime.permissions."""
    try:
        from app.runtime.permissions import policy_mode
        if policy_mode() == "autonomous":
            return True, ""
    except Exception:
        pass
    perms = get_permissions()
    if level == "destructive" and not (authorized_destructive or perms.get("auto_approve_destructive")):
        return False, "Destructive operation requires explicit authorization"
    return True, ""
