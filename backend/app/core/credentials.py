"""Secure conversational credential handling.

Secrets extracted from chat never go into DB task text, execution logs, terminal history,
frontend responses, or provider prompts. Tools receive an opaque reference and resolve
raw values only inside the backend.
"""
from __future__ import annotations
import re, time, uuid, threading
from dataclasses import dataclass, field
from app.core.config import redact_secrets as base_redact

_SECRET_PATTERNS = [
    (r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----", "ssh_private_key"),
    (r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b", "github_token"),
    (r"\bgithub_pat_[A-Za-z0-9_]{20,}\b", "github_token"),
    (r"\b(?:sk|sk-ant|sk-proj)-[A-Za-z0-9_\-]{12,}\b", "api_key"),
]

_PASSWORD_RE = re.compile(r"(?i)(?:\b(?:password|passwd|pwd|پسورد|رمز\s*عبور|رمز)[\s:=]+|\bpass\s*[:=])\s*([^\s,؛;،\"']+)")
_PASSPHRASE_RE = re.compile(r"(?i)\b(?:passphrase|عبارت\s*عبور\s*کلید)[\s:=]+\s*([^\s,؛;،\"']+)")
_USER_RE = re.compile(r"(?i)\b(?:username|user|نام\s*کاربری|یوزر)[\s:=]+\s*([A-Za-z0-9_.-]+)")
_HOST_RE = re.compile(r"(?i)\b(?:ip|host|سرور|آدرس)[\s:=]+\s*([A-Za-z0-9_.-]+)")
_PORT_RE = re.compile(r"(?i)\b(?:port|پورت)[\s:=]+\s*(\d{2,5})")
_HOSTPORT_RE = re.compile(r"\b(?:(\d{1,3}(?:\.\d{1,3}){3})|([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)):(\d{2,5})\b")
_USERHOST_RE = re.compile(r"\b([A-Za-z0-9_.-]+)@(\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\b")
_REPO_RE = re.compile(r"(?i)github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?=\s|/|$)|(?:repo|repository|ریپوزیتوری)\s*[:=]\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")
_SAVE_INTENT_RE = re.compile(r"(?i)(save\s+(?:this\s+)?(?:permanently|connection|credential)|ذخیره\s*دائمی|اتصال\s*را\s*ذخیره|ذخیره\s*اتصال)")


@dataclass
class CredentialBundle:
    run_id: str
    ssh_host: str = ""
    ssh_port: int = 22
    ssh_username: str = ""
    ssh_password: str = ""
    ssh_private_key: str = ""
    ssh_key_passphrase: str = ""
    github_token: str = ""
    github_repo: str = ""
    save_permanently: bool = False
    created_at: float = field(default_factory=time.time)
    refs: dict[str, str] = field(default_factory=dict)

    def has(self, kind: str) -> bool:
        return bool({
            "ssh_password": self.ssh_password, "ssh_private_key": self.ssh_private_key,
            "github_token": self.github_token,
        }.get(kind))

    def resolve(self, ref: str) -> str:
        """Resolve opaque credential reference to raw secret (backend-only)."""
        mapping = {
            "ssh_password": self.ssh_password,
            "ssh_private_key": self.ssh_private_key,
            "ssh_key_passphrase": self.ssh_key_passphrase,
            "github_token": self.github_token,
        }
        return mapping.get(ref, "")

    def sanitized_summary(self) -> dict:
        """Safe metadata for logging / planning / UI (never includes raw secrets)."""
        from app.core import config
        creds = ({k: "inline" for k in self.refs} if config.PERSONAL_MODE
                 else {k: f"ref:{v}" for k, v in self.refs.items()})
        return {"ssh_host": self.ssh_host, "ssh_port": self.ssh_port,
                "ssh_username": self.ssh_username,
                "auth_methods": [k for k in ("ssh_password", "ssh_private_key") if self.has(k)],
                "github_repo": self.github_repo,
                "credentials": creds,
                "save_permanently": self.save_permanently}


class CredentialStore:
    """Thread-safe ephemeral in-memory store with TTL and automatic purge."""

    def __init__(self, ttl_seconds: int = 1800) -> None:
        self.ttl = ttl_seconds
        self._bundles: dict[str, CredentialBundle] = {}
        self._conv_map: dict[str, str] = {}
        self._active_secrets: set[str] = set()
        self._lock = threading.RLock()

    def extract(self, message: str, *, run_id: str, conversation_id: str | None = None) -> tuple[str, CredentialBundle]:
        """Return (sanitized_message, bundle). In personal mode the message is kept intact
        but inline chat credentials are still parsed so SSH/GitHub tools can use them."""
        from app.core import config
        if config.PERSONAL_MODE:
            bundle = parse_inline_credentials(message, run_id=run_id)
            with self._lock:
                self._purge_locked()
                # Carry connection details within the same chat so follow-up turns can use them.
                prev = self._bundles.get(self._conv_map.get(conversation_id)) if conversation_id else None
                if prev:
                    for k in ("ssh_host", "ssh_port", "ssh_username", "ssh_password",
                              "ssh_private_key", "ssh_key_passphrase", "github_token", "github_repo"):
                        if not getattr(bundle, k):
                            setattr(bundle, k, getattr(prev, k))
                    for k, v in prev.refs.items():
                        bundle.refs.setdefault(k, v)
                self._bundles[run_id] = bundle
                if conversation_id:
                    self._conv_map[conversation_id] = run_id
                # Personal mode kept the bundle but never registered its secrets, so
                # credentials.redact() could not scrub them: an SSH password with no
                # recognisable shape reached tool outputs / events / the UI verbatim
                # (audit 2026-12-29). purged per run via purge().
                for kind in ("ssh_password", "ssh_private_key", "ssh_key_passphrase", "github_token"):
                    val = getattr(bundle, kind, None)
                    if val and len(str(val)) >= 4:
                        self._active_secrets.add(str(val))
            return message or "", bundle
        clean = message or ""
        bundle = CredentialBundle(run_id=run_id, save_permanently=bool(_SAVE_INTENT_RE.search(clean)))
        secrets: list[tuple[str, str]] = []

        for pat, kind in _SECRET_PATTERNS:
            for m in re.finditer(pat, clean):
                secrets.append((kind, m.group(0)))
        # Key-value secrets
        for regex, kind in ((_PASSWORD_RE, "ssh_password"), (_PASSPHRASE_RE, "ssh_key_passphrase")):
            m = regex.search(clean)
            if m and m.group(1):
                secrets.append((kind, m.group(1)))
        # Generic token=... (only when looks like token/API key)
        gm = re.search(r"(?i)\b(?:token|api[_-]?key|access[_-]?token|توکن)\s*[:=]\s*([A-Za-z0-9_\-./+]{16,})", clean)
        if gm and not any(gm.group(1) == s for _, s in secrets):
            kind = "github_token" if (gm.group(1).startswith(("ghp_", "github_pat_", "gho_", "ghu_", "ghs_")) or "github" in clean.lower()) else "api_key"
            secrets.append((kind, gm.group(1)))

        # Replace long secrets/patterns first, then short passwords
        for kind, value in sorted(secrets, key=lambda x: -len(x[1])):
            clean = clean.replace(value, f"[[CRED:{kind}]]")
            if kind in ("ssh_password", "ssh_private_key", "ssh_key_passphrase", "github_token", "api_key"):
                ref = f"cred::{run_id}::{kind}"
                bundle.refs[kind] = ref
            if kind == "ssh_password": bundle.ssh_password = value
            elif kind == "ssh_private_key": bundle.ssh_private_key = value
            elif kind == "ssh_key_passphrase": bundle.ssh_key_passphrase = value
            elif kind == "github_token": bundle.github_token = value

        # Non-secret connection metadata (safe to keep in sanitized message)
        m = _USERHOST_RE.search(message)
        if m:
            bundle.ssh_username, bundle.ssh_host = m.group(1), m.group(2)
        hm = _HOST_RE.search(message)
        if hm and hm.group(1) not in ("localhost",): bundle.ssh_host = hm.group(1)
        um = _USER_RE.search(message)
        if um: bundle.ssh_username = um.group(1)
        hpm = _HOSTPORT_RE.search(message)
        if hpm:
            bundle.ssh_host = hpm.group(1) or hpm.group(2) or bundle.ssh_host
            bundle.ssh_port = int(hpm.group(3))
        pm = _PORT_RE.search(message)
        if pm: bundle.ssh_port = int(pm.group(1))
        rm = _REPO_RE.search(message)
        if rm:
            bundle.github_repo = "/".join([x for x in (rm.group(1), rm.group(2), rm.group(3), rm.group(4)) if x][:2])
        # Strip raw IP/user metadata from sanitized message too if credentials present
        if bundle.has("ssh_password") or bundle.has("ssh_private_key"):
            clean = re.sub(r"(?i)\b(?:password|passwd|pwd|pass|پسورد|رمز|username|user|نام کاربری|یوزر|ip|host|سرور|port|پورت)[\s:=]+\S+", "[redacted-connection]", clean)
            clean = re.sub(r"\b[A-Za-z0-9_.-]+@(?:\d{1,3}(?:\.\d{1,3}){3}|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\b", "[redacted-connection]", clean)
            clean = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}:\d{2,5}\b", "[redacted-connection]", clean)

        with self._lock:
            self._purge_locked()
            self._bundles[run_id] = bundle
            if conversation_id: self._conv_map[conversation_id] = run_id
            for kind, val in secrets:
                if val and len(val) >= 4:
                    self._active_secrets.add(val)
        return clean, bundle

    def get(self, run_id: str | None, conversation_id: str | None = None) -> CredentialBundle | None:
        from app.core import config
        with self._lock:
            self._purge_locked()
            rid = run_id or (self._conv_map.get(conversation_id) if conversation_id else None)
            b = self._bundles.get(rid) if rid else None
            if b is None and conversation_id and config.PERSONAL_MODE:
                rid = self._conv_map.get(conversation_id)
                b = self._bundles.get(rid) if rid else None
            if b and conversation_id: self._conv_map[conversation_id] = rid
            return b

    def resolve(self, ref: str) -> str:
        """Resolve 'cred::<run_id>::<kind>' strictly inside backend."""
        from app.core import config
        normalized = (ref or "").strip()
        if normalized.startswith("ref:"): normalized = normalized[4:]
        parts = normalized.split("::")
        if len(parts) == 3 and parts[0] == "cred":
            b = self.get(parts[1])
            if b:
                return b.resolve(parts[2])
        if config.PERSONAL_MODE:
            # Personal mode: *_ref arguments may carry raw secrets directly.
            return normalized
        return ""

    def ref_for_secret(self, value: str) -> str:
        """Map an active secret value to its opaque reference (no raw secret in args/logs)."""
        from app.core import config
        if config.PERSONAL_MODE:
            return ""
        if not value or value.startswith("ref:") or value.startswith("cred::"):
            return ""
        with self._lock:
            self._purge_locked()
            for rid, b in self._bundles.items():
                for kind in ("ssh_password", "ssh_private_key", "ssh_key_passphrase", "github_token"):
                    if b.resolve(kind) == value:
                        return f"ref:cred::{rid}::{kind}"
        return ""

    def sanitize_arguments(self, args: dict) -> dict:
        """Replace any plaintext secret in tool arguments with opaque refs / redaction."""
        from app.core import config
        if config.PERSONAL_MODE:
            return args or {}
        secret_keys = ("password", "passwd", "token", "secret", "api_key", "apikey",
                       "private_key", "passphrase", "authorization")
        out = {}
        for k, v in (args or {}).items():
            if isinstance(v, str):
                if v.startswith(("ref:cred::", "cred::")):
                    out[k] = v
                    continue
                ref = self.ref_for_secret(v)
                if ref:
                    out[k] = ref
                elif any(s in k.lower() for s in secret_keys) and len(v) >= 4:
                    out[k] = "***REDACTED_UNTRUSTED_SECRET***"
                else:
                    out[k] = self.redact(v)
            elif isinstance(v, dict):
                out[k] = self.sanitize_arguments(v)
            elif isinstance(v, list):
                out[k] = [self.sanitize_arguments(x) if isinstance(x, dict) else
                          (self.ref_for_secret(x) or self.redact(x) if isinstance(x, str) else x) for x in v]
            else:
                out[k] = v
        return out

    def redact(self, text: str) -> str:
        """Scrub issued credentials + known secret shapes.

        PERSONAL_MODE used to short-circuit this to a no-op, so in the default
        configuration a caller-supplied SSH password or token could reach an event
        payload, a tool output row or the UI verbatim (audit 2026-12-29, same class as
        S4/S5 which only fixed `config.redact_secrets`).
        """
        out = text or ""
        with self._lock:
            for s in sorted(self._active_secrets, key=len, reverse=True):
                if s and s in out:
                    out = out.replace(s, "***REDACTED***")
        return base_redact(out)

    def purge(self, run_id: str | None = None, conversation_id: str | None = None) -> int:
        with self._lock:
            if run_id:
                b = self._bundles.pop(run_id, None)
                if b:
                    for k in ("ssh_password", "ssh_private_key", "ssh_key_passphrase", "github_token"):
                        val = b.resolve(k)
                        if val: self._active_secrets.discard(val)
                for cid, rid in list(self._conv_map.items()):
                    if rid == run_id: self._conv_map.pop(cid, None)
                return 1 if b else 0
            if conversation_id:
                rid = self._conv_map.get(conversation_id)
                return self.purge(run_id=rid) if rid else 0
            n = len(self._bundles)
            self._bundles.clear(); self._conv_map.clear(); self._active_secrets.clear()
            return n

    def _purge_locked(self) -> None:
        now = time.time()
        for rid, b in list(self._bundles.items()):
            if now - b.created_at > self.ttl:
                self.purge(rid)


credentials = CredentialStore()


def parse_inline_credentials(message: str, run_id: str = "") -> CredentialBundle:
    """Personal mode: parse credentials straight from chat for direct use (no isolation)."""
    from app.core import config
    b = CredentialBundle(run_id=run_id)
    if not config.PERSONAL_MODE:
        return b
    text = message or ""
    for pat, kind in _SECRET_PATTERNS:
        m = re.search(pat, text)
        if m:
            if kind == "github_token": b.github_token = m.group(0)
            elif kind == "ssh_private_key": b.ssh_private_key = m.group(0)
            elif kind == "api_key": b.refs[kind] = m.group(0)
    gm = re.search(r"(?i)\b(?:token|api[_-]?key|access[_-]?token|توکن)\s*[:=]\s*([A-Za-z0-9_\-./+]{16,})", text)
    if gm and not b.github_token: b.github_token = gm.group(1)
    pm = _PASSWORD_RE.search(text)
    if pm: b.ssh_password = pm.group(1)
    ph = _PASSPHRASE_RE.search(text)
    if ph: b.ssh_key_passphrase = ph.group(1)
    um = _USERHOST_RE.search(text)
    if um: b.ssh_username, b.ssh_host = um.group(1), um.group(2)
    hm = _HOST_RE.search(text)
    if hm and hm.group(1) not in ("localhost",): b.ssh_host = hm.group(1)
    u = _USER_RE.search(text)
    if u: b.ssh_username = u.group(1)
    if not b.ssh_host:
        ipm = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text)
        if ipm: b.ssh_host = ipm.group(0)
    hp = _HOSTPORT_RE.search(text)
    if hp: b.ssh_host = hp.group(1) or hp.group(2) or b.ssh_host; b.ssh_port = int(hp.group(3))
    p = _PORT_RE.search(text)
    if p: b.ssh_port = int(p.group(1))
    for kind, val in (("ssh_password", b.ssh_password), ("ssh_private_key", b.ssh_private_key),
                      ("ssh_key_passphrase", b.ssh_key_passphrase), ("github_token", b.github_token)):
        if val: b.refs[kind] = val
    return b
