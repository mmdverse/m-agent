"""Security primitives (audit S1-S10, PHASE 1.4).

* Real encryption for secrets at rest (Fernet, AES-128-CBC + HMAC) with a key file
  the user owns, plus transparent migration of the old `base64(salt+key)` values.
* Always-on redaction (the old one was a no-op whenever PERSONAL_MODE was true,
  which was the default).
* Local API token for REST + WebSocket, with a loopback-only convenience mode so
  the frozen frontend keeps working on 127.0.0.1 without a token while any remote
  or proxied caller must present one.
* Structural command denial instead of a three-pattern regex.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import stat
from pathlib import Path
from typing import Any

PREFIX_V1 = "enc:v1:"
_LEGACY_SALT = "m-agent-local-key-v1"

REDACT_PATTERNS = [
    (re.compile(r"(?i)\b(gh[pousr]_[A-Za-z0-9]{16,})"), "***REDACTED***"),
    (re.compile(r"(?i)\b(sk-[A-Za-z0-9_\-]{12,})"), "***REDACTED***"),
    (re.compile(r"(?i)\b(xox[baprs]-[A-Za-z0-9-]{10,})"), "***REDACTED***"),
    (re.compile(r"(?i)\b(AKIA[0-9A-Z]{16})\b"), "***REDACTED***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1***REDACTED***"),
    # `[^\s'\"\\]` — a backslash must never be swallowed: redaction also runs over
    # JSON text, where eating the `\` of an escaped quote corrupts the document
    # (audit 2026-12-29: "Extra data: line 1 column 231" killed a whole chat turn).
    (re.compile(r"(?i)((?:api[_-]?key|token|secret|password|passwd|pwd|authorization)\s*[:=]\s*)"
                r"(['\"]?)([^\s'\"\\]{6,})"), r"\1\2***REDACTED***"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{20,}?-----END [A-Z ]*PRIVATE KEY-----"),
     "***PRIVATE KEY REDACTED***"),
]


def redact(text: Any) -> str:
    out = str(text if text is not None else "")
    for pat, repl in REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def contains_secret(text: str) -> bool:
    return any(p.search(str(text or "")) for p, _ in REDACT_PATTERNS)


# --------------------------------------------------------------------- secret box
def _key_path() -> Path:
    from app.core import config
    return Path(config.DATA_DIR) / ".secret.key"


def _load_key() -> bytes | None:
    p = _key_path()
    if not p.is_file():
        return None
    try:
        raw = p.read_bytes().strip()
    except OSError:
        return None
    return raw or None


def _create_key() -> bytes:
    p = _key_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    key = base64.urlsafe_b64encode(secrets.token_bytes(32))
    p.write_bytes(key)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return key


class SecretBox:
    """Fernet when `cryptography` is present, otherwise an explicit, loud failure."""

    def __init__(self) -> None:
        self.error = ""
        self.backend = "none"
        try:
            from cryptography.fernet import Fernet  # noqa: F401
            self.backend = "fernet"
        except Exception as e:  # pragma: no cover
            self.error = f"cryptography unavailable: {e}"
        self._fernet = None

    def _fernet_obj(self):
        if self.backend != "fernet":
            return None
        if self._fernet is None:
            from cryptography.fernet import Fernet
            key = _load_key() or _create_key()
            self._fernet = Fernet(key)
        return self._fernet

    def encrypt(self, plaintext: str) -> str:
        s = str(plaintext or "")
        if not s:
            return ""
        f = self._fernet_obj()
        if f is None:
            # never pretend: mark clearly that value is not encrypted
            return "plain:v1:" + s
        return PREFIX_V1 + f.encrypt(s.encode("utf-8")).decode("ascii")

    def decrypt(self, stored: str | None) -> str:
        s = str(stored or "")
        if not s:
            return ""
        if s.startswith(PREFIX_V1):
            f = self._fernet_obj()
            if f is None:
                self.error = "cannot decrypt: cryptography unavailable"
                return ""
            try:
                return f.decrypt(s[len(PREFIX_V1):].encode("ascii")).decode("utf-8")
            except Exception as e:
                self.error = f"decrypt failed: {e}"
                return ""
        if s.startswith("plain:v1:"):
            return s[len("plain:v1:"):]
        # legacy obfuscation: base64(salt + key)
        try:
            raw = base64.urlsafe_b64decode(s.encode("ascii")).decode("utf-8")
            if raw.startswith(_LEGACY_SALT):
                return raw[len(_LEGACY_SALT):]
        except Exception:
            pass
        return s  # plaintext from a very old build: pass through, caller may re-save

    def is_encrypted(self, stored: str | None) -> bool:
        return str(stored or "").startswith(PREFIX_V1)

    def status(self) -> dict[str, Any]:
        return {"backend": self.backend, "key_file": str(_key_path()),
                "key_exists": _key_path().is_file(), "error": self.error}


box = SecretBox()


# --------------------------------------------------------------------- auth token
def _token_path() -> Path:
    from app.core import config
    return Path(config.DATA_DIR) / ".api_token"


def get_or_create_token() -> str:
    p = _token_path()
    if p.is_file():
        try:
            tok = p.read_text(encoding="utf-8").strip()
            if tok:
                return tok
        except OSError:
            pass
    p.parent.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_urlsafe(32)
    p.write_text(tok, encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return tok


def token_matches(presented: str | None) -> bool:
    expected = get_or_create_token()
    if not presented:
        return False
    return hmac.compare_digest(str(presented).strip(), expected)


def is_loopback(host: str | None) -> bool:
    h = (host or "").strip().lower()
    if h in ("localhost", "testclient", ""):
        return h in ("localhost", "testclient")
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def auth_mode() -> str:
    """`loopback` (default): token required only for non-loopback callers.
    `always`: token required for every API call. `off`: disabled (not recommended)."""
    mode = (os.environ.get("M_AGENT_AUTH", "loopback") or "loopback").strip().lower()
    return mode if mode in ("loopback", "always", "off") else "loopback"


def extract_token(headers: dict[str, str], query: dict[str, str] | None = None) -> str | None:
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (query or {}).get("token") or headers.get("x-api-token")


def check_request(*, client_host: str | None, headers: dict[str, str],
                  query: dict[str, str] | None = None, path: str = "") -> tuple[bool, str]:
    mode = auth_mode()
    if mode == "off" or path in ("/api/health", "/health"):
        return True, "auth off"
    if mode == "loopback" and is_loopback(client_host):
        return True, "loopback"
    tok = extract_token(headers, query)
    if token_matches(tok):
        return True, "token"
    return False, "missing or invalid API token"


# --------------------------------------------------------------------- command denial
DESTRUCTIVE_STRUCTURES = [
    (re.compile(r"(?i)\brm\s+(-\w+\s+)*-\w*[rf]\w*[^\n]*\s/(?:\s|$|\*)"), "recursive/forced delete of /"),
    (re.compile(r"(?i)\brm\s+[^\n]*(?:\$\{?HOME\}?|~)(?:\s|$|/)"), "delete of the home directory"),
    (re.compile(r"(?i)\bfind\s+[^\n]*\s-delete\b"), "find -delete"),
    (re.compile(r"(?i)\b(mkfs|wipefs|shred)\b"), "filesystem destroy"),
    (re.compile(r"(?i)\bdd\b[^\n]*\bof=/dev/"), "raw device write"),
    (re.compile(r"(?i)\b(>\s*/dev/(sd|nvme|mmcblk))"), "raw device redirect"),
    (re.compile(r"(?i)\b(chmod|chown)\s+-\w*R\w*\s+/(\s|$)"), "recursive permission change on /"),
    (re.compile(r"(?i)\b(curl|wget)\b[^\n]*\|\s*(sudo\s+)?(ba|z|k)?sh\b"), "remote script piped to shell"),
    (re.compile(r"(?i)\b(shutdown|reboot|halt|poweroff)\b"), "host power control"),
    (re.compile(r"(?i)\bgit\s+push\b[^\n]*(--force|\s-f\b)"), "force push"),
    (re.compile(r"(?i)\b:\(\)\s*\{.*\|.*\};?\s*:"), "fork bomb"),
    (re.compile(r"(?i)\btruncate\s+-s\s*0\s+/"), "truncate of a system file"),
]


# Deletion inside these roots is ordinary workspace cleanup, never "destructive".
def _safe_delete_roots() -> tuple[str, ...]:
    import os
    roots = []
    for env in ("M_AGENT_WORKSPACE_DIR", "M_AGENT_DATA_DIR"):
        v = os.getenv(env)
        if v:
            roots.append(os.path.abspath(v))
    try:
        from app.core import config
        roots.extend([os.path.abspath(str(config.WORKSPACE_DIR)),
                      os.path.abspath(str(config.DATA_DIR))])
    except Exception:
        pass
    roots.append("/tmp")
    return tuple(dict.fromkeys(roots))


def _rm_is_destructive(command: str) -> tuple[bool, str]:
    """`rm -rf workspace/tmp/x` is fine; `rm -rf /var/www` is not.

    The old rule matched *every* `rm -f`, which made ordinary sandbox cleanup ask
    for approval. Scope matters, so the decision is made per target.
    """
    import os
    import shlex

    roots = _safe_delete_roots()
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    for i, tok in enumerate(tokens):
        if os.path.basename(tok) != "rm":
            continue
        args = []
        for a in tokens[i + 1:]:
            if a in ("|", "&&", "||", ";", ">", ">>"):
                break
            args.append(a)
        flags = [a for a in args if a.startswith("-")]
        paths = [a for a in args if not a.startswith("-")]
        recursive = any("r" in f for f in flags) or "--recursive" in flags
        forced = any("f" in f for f in flags) or "--force" in flags
        wildcard = any("*" in p or "?" in p for p in paths)
        for p in paths:
            expanded = p.replace("$HOME", os.path.expanduser("~")).replace("${HOME}", os.path.expanduser("~"))
            if expanded.startswith("~"):
                expanded = os.path.expanduser(expanded)
            if not expanded.startswith("/"):
                continue  # relative path: inside the working directory -> fine
            target = os.path.abspath(expanded)
            if target in ("/", "/bin", "/etc", "/usr", "/var", "/boot", "/home", "/root", "/opt", "/srv"):
                return True, f"delete of protected path {target}"
            if not any(target == r or target.startswith(r.rstrip('/') + "/") for r in roots):
                return True, f"delete outside the workspace: {target}"
            if wildcard and recursive:
                return True, f"recursive wildcard delete: {target}"
        if recursive and forced and not paths:
            return True, "bare 'rm -rf' without a target"
    return False, ""


def classify_command(command: str) -> dict[str, Any]:
    """Return {destructive, reason}. Structural, not a 3-item blacklist."""
    c = str(command or "")
    hit, why = _rm_is_destructive(c)
    if hit:
        return {"destructive": True, "reason": why, "pattern": "rm"}
    for pat, reason in DESTRUCTIVE_STRUCTURES:
        if pat.search(c):
            return {"destructive": True, "reason": reason, "pattern": pat.pattern[:80]}
    return {"destructive": False, "reason": "", "pattern": ""}


def status() -> dict[str, Any]:
    from app.core import config
    return {"encryption": box.status(), "auth_mode": auth_mode(),
            "token_file": str(_token_path()), "token_exists": _token_path().is_file(),
            "redaction": "always-on", "personal_mode": bool(getattr(config, "PERSONAL_MODE", False)),
            "destructive_patterns": len(DESTRUCTIVE_STRUCTURES)}


def migrate_provider_keys(db) -> dict[str, Any]:
    """Re-encrypt legacy provider keys in place. Idempotent."""
    from app.database.models import Provider
    changed = 0
    skipped = 0
    for p in db.query(Provider).all():
        cur = p.api_key_enc or ""
        if not cur:
            continue
        if box.is_encrypted(cur):
            skipped += 1
            continue
        plain = box.decrypt(cur)
        if not plain:
            skipped += 1
            continue
        p.api_key_enc = box.encrypt(plain)
        changed += 1
    if changed:
        db.commit()
    return {"encrypted": changed, "already": skipped}
