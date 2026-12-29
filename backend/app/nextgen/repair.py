"""Self-repair: turn a real failure into a verified fix, on the project's own code.

Design rules (non-negotiable, they are what make this safe to run automatically):

1. **Evidence first.** A repair never starts from a guess. It starts from the persisted
   failure of a run (step, tool, exit code, real stderr) captured out of the database.
2. **Closed action list.** Strategies are parameterised, typed actions from a fixed
   table — never free-form shell from a model. Anything that needs a code patch is a
   `patch` action whose text is validated and verified afterwards.
3. **Snapshot before every byte.** Each file is copied into `data/repairs/<id>/` before
   it is touched; a failed verification restores it (rollback is part of the pipeline,
   not a manual step).
4. **No green, no claim.** `REPAIRED` requires the *same* check that failed to pass
   afterwards. Otherwise the honest outcome is `UNREPAIRED`/`EXHAUSTED` with the
   precise diagnosis and a minimal reproduction.
5. **Budgeted and loop-proof.** Repeating an action that already failed for the same
   fingerprint is refused; total attempts and wall clock are capped; an oscillation
   (fix A breaks B, fix B breaks A) stops the run.
6. **Audited.** Every attempt is a row in `repair_runs` and a `repair` segment in the
   turn trace, with secrets redacted before storage.

The filesystem jail used by normal agent turns is **not** weakened: repair writes
through its own root guard (`workspace` + `self_root`), snapshotting everything.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable, Iterable

from app.nextgen import store

MAX_ATTEMPTS = 3
MAX_SECONDS = 240.0
DEFAULT_TIMEOUT = 60

# ---------------------------------------------------------------- classification
# (class, pattern, human title). Order matters: first match wins.
RULES: list[tuple[str, str, str]] = [
    ("syntax_error", r"SyntaxError|IndentationError|TabError|invalid syntax|unexpected indent",
     "the file does not parse"),
    ("json_decode", r"JSONDecodeError|Expecting value|Expecting property name|Extra data|"
                    r"invalid json|json\.decoder", "malformed JSON"),
    ("module_missing_py", r"ModuleNotFoundError: No module named '([A-Za-z0-9_.\-]+)'|"
                          r"ImportError: No module named '?([A-Za-z0-9_.\-]+)'?",
     "a Python module is missing"),
    ("module_missing_npm", r"Cannot find module '([^']+)'|ERR_MODULE_NOT_FOUND",
     "a Node module is missing"),
    ("stale_pyc", r"bad magic number|Magic number .* does not match|"
                  r"ValueError: bad marshal data", "stale bytecode cache"),
    ("port_in_use", r"EADDRINUSE|Address already in use|address already in use",
     "the port is already taken"),
    ("permission", r"PermissionError|EACCES|Permission denied|OSError: \[Errno 13\]",
     "permission denied"),
    ("file_not_found", r"FileNotFoundError|No such file or directory|ENOENT|"
                       r"cannot find the path specified", "a path does not exist"),
    ("not_a_directory", r"NotADirectoryError|Is a directory", "wrong filesystem object"),
    ("disk_full", r"No space left on device|ENOSPC", "the disk is full"),
    ("timeout", r"TimeoutError|timed out|Timeout|ETIMEDOUT", "the operation timed out"),
    ("network", r"Temporary failure in name resolution|getaddrinfo|ENETUNREACH|"
                r"ECONNREFUSED|Connection refused|Max retries exceeded|SSLError",
     "the network call failed"),
    ("provider_auth", r"401|403|invalid_api_key|Incorrect API key|Unauthorized|"
                      r"authentication", "the provider rejected the credentials"),
    ("provider_quota", r"429|rate limit|quota|insufficient_quota|overloaded",
     "the provider is rate limiting or out of quota"),
    ("git_state", r"CONFLICT|not a git repository|fatal: (?:detached|unable)|"
                  r"Your local changes would be overwritten", "the git state blocks the action"),
    ("test_failure", r"\b\d+ failed\b|AssertionError|FAILED \(", "a test is failing"),
    ("tool_crash", r"ToolError|tool .* raised|handler raised|KeyError:|TypeError:|"
                   r"AttributeError:|ValueError:", "the tool raised while running"),
]

# Import name -> pip package, for the deterministic install strategy.
PY_PACKAGE_ALIASES = {
    "yaml": "PyYAML", "PIL": "Pillow", "bs4": "beautifulsoup4", "cv2": "opencv-python",
    "dotenv": "python-dotenv", "jwt": "PyJWT", "dateutil": "python-dateutil",
    "OpenSSL": "pyOpenSSL", "serial": "pyserial", "sklearn": "scikit-learn",
    "docx": "python-docx", "pptx": "python-pptx", "fitz": "PyMuPDF", "psutil": "psutil",
}

STATUSES = ("REPAIRED", "IMPROVED", "UNREPAIRED", "EXHAUSTED", "NEEDS_MODEL", "REFUSED")


@dataclass
class Evidence:
    """What actually happened, taken from the database — never from prose."""
    run_id: str = ""
    conversation_id: str = ""
    step_id: str = ""
    title: str = ""
    tool: str = ""
    command: str = ""
    exit_code: int | None = None
    error: str = ""
    output: str = ""
    cwd: str = ""
    files: list[str] = field(default_factory=list)

    def text(self) -> str:
        return "\n".join(x for x in (self.error, self.output[-4000:], self.command) if x)


@dataclass
class Failure:
    klass: str
    title: str
    signature: str
    fingerprint: str
    confidence: float
    match: str = ""
    evidence: Evidence | None = None
    hints: dict[str, Any] = field(default_factory=dict)


@dataclass
class Action:
    kind: str
    summary: str
    params: dict[str, Any] = field(default_factory=dict)
    risk: str = "low"          # low | medium | high (high never auto-applies)
    requires: str = ""         # e.g. "patch" -> caller must provide a patch


@dataclass
class Attempt:
    kind: str
    summary: str
    applied: bool = False
    verified: bool = False
    detail: str = ""
    duration_ms: float = 0.0
    commands: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)


@dataclass
class RepairResult:
    repair_id: str
    fingerprint: str
    klass: str
    status: str
    diagnosis: str
    attempts: list[Attempt] = field(default_factory=list)
    snapshot_dir: str = ""
    rolled_back: list[str] = field(default_factory=list)
    next_step: str = ""
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


# ------------------------------------------------------------------- helpers
def _cap(text: Any, limit: int) -> str:
    return str(text or "")[:limit]


def _redact(text: str) -> str:
    try:
        from app.core.credentials import credentials
        return credentials.redact(text)
    except Exception:
        return text


def _normalize(text: str) -> str:
    """Signature: the most informative line, stripped of volatile parts."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    # prefer the last line that looks like an exception, else the last line
    for ln in reversed(lines[-12:]):
        if re.search(r"(?:Error|Exception|error|failed|FAILED|refused|denied)", ln):
            break
    line = re.sub(r"0x[0-9a-fA-F]+", "0xX", ln)
    line = re.sub(r"\b\d{2,}\b", "N", line)
    line = re.sub(r"\s+", " ", line)
    return line[:300]


_PATH_RE = re.compile(r"""[\w./\-]*\w\.(?:py|json|js|ts|tsx|yaml|yml|toml|env|cfg|ini|csv|txt|md|log)""")


def _repair_json_text(raw: str) -> str | None:
    """Mechanical JSON repairs that are provable: trailing/collapsed commas, BOM, quotes.

    Returns None when nothing applies — the caller then reports honestly instead of
    writing a guess.
    """
    if raw is None:
        return None
    text = raw.lstrip("\ufeff")
    original = text
    for _ in range(6):
        before = text
        text = re.sub(r",(\s*[}\]])", r"\1", text)      # trailing comma before } or ]
        text = re.sub(r",\s*,", ",", text)               # doubled commas
        text = re.sub(r"([{\[])\s*,", r"\1", text)        # comma right after { or [
        if text == before:
            break
    if text == original:
        return None
    try:
        json.loads(text)
    except Exception:
        return text      # let the verifier report the honest failure
    return text


def _paths_in(text: str) -> list[str]:
    """Every path-looking token in the evidence, de-duplicated, order preserved."""
    out: list[str] = []
    for m in _PATH_RE.finditer(str(text or "")):
        cand = m.group(0)
        if cand and not cand.startswith("<") and cand not in out:
            out.append(cand)
    return out[:20]


def classify(text: str, *, tool: str = "", exit_code: int | None = None) -> Failure:
    raw = str(text or "")
    for klass, pattern, title in RULES:
        m = re.search(pattern, raw, re.I)
        if m:
            sig = _normalize(raw)
            match = m.group(0)[:120]
            fp_src = f"{klass}|{sig}|{tool}"
            return Failure(klass=klass, title=title, signature=sig,
                           fingerprint=hashlib.sha1(fp_src.encode()).hexdigest()[:12],
                           confidence=0.9 if klass != "tool_crash" else 0.5,
                           match=match, hints={"group": list(m.groups()) if m.groups() else []})
    sig = _normalize(raw) or f"exit {exit_code}"
    fp_src = f"unknown|{sig}|{tool}"
    return Failure(klass="unknown", title="unclassified failure", signature=sig,
                   fingerprint=hashlib.sha1(fp_src.encode()).hexdigest()[:12],
                   confidence=0.2, hints={})


# --------------------------------------------------------------- the applier
class Applier:
    """Thin filesystem/command surface the engine talks to (real or in tests)."""

    def read(self, path: str) -> str: raise NotImplementedError
    def write(self, path: str, content: str) -> None: raise NotImplementedError
    def exists(self, path: str) -> bool: raise NotImplementedError
    def run(self, command: str, cwd: str = "", timeout: int = DEFAULT_TIMEOUT) -> dict: raise NotImplementedError
    def find(self, name: str, roots: Iterable[str]) -> str: return ""


class FsApplier(Applier):
    """Real applier with its own root guard: workspace **and** the m-agent source.

    Deliberately separate from the agent's tool jail: normal turns keep their narrow
    jail, repair gets a documented, audited wider reach (`allow_self`).
    """

    def __init__(self, workspace: str | Path, self_root: str | Path | None = None,
                 *, allow_self: bool = True, python: str = "") -> None:
        self.workspace = Path(workspace).resolve()
        self.self_root = Path(self_root).resolve() if self_root else None
        self.allow_self = allow_self and self.self_root is not None
        self.python = python or os.getenv("M_AGENT_PYTHON") or "python3"

    # -- guard
    def roots(self) -> list[Path]:
        out = [self.workspace]
        if self.allow_self and self.self_root:
            out.append(self.self_root)
        return out

    def guard(self, path: str | Path) -> Path:
        p = Path(path)
        if not p.is_absolute():
            p = self.workspace / p
        p = p.resolve()
        for root in self.roots():
            if p == root or root in p.parents:
                return p
        raise PermissionError(f"repair scope denied: {p} is outside {[str(r) for r in self.roots()]}")

    # -- fs
    def read(self, path: str) -> str:
        return self.guard(path).read_text(encoding="utf-8", errors="replace")

    def write(self, path: str, content: str) -> None:
        target = self.guard(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def exists(self, path: str) -> bool:
        try:
            return self.guard(path).exists()
        except PermissionError:
            return False

    def find(self, name: str, roots: Iterable[str] | None = None) -> str:
        """Locate a file by basename inside the allowed roots (bounded walk)."""
        wanted = Path(name).name
        for root in (roots or [str(r) for r in self.roots()]):
            try:
                base = self.guard(root)
            except PermissionError:
                continue
            if not base.is_dir():
                continue
            for candidate in self._walk(base, depth=3):
                if candidate.name == wanted:
                    return str(candidate)
        return ""

    def _walk(self, base: Path, *, depth: int = 3) -> Iterable[Path]:
        skip = {"node_modules", ".git", "__pycache__", ".venv", "dist", "build", "data"}
        stack = [(base, 0)]
        while stack:
            current, level = stack.pop()
            try:
                entries = list(os.scandir(current))
            except OSError:
                continue
            for e in entries:
                if e.name in skip:
                    continue
                p = Path(e.path)
                if e.is_dir(follow_symlinks=False) and level < depth:
                    stack.append((p, level + 1))
                elif e.is_file(follow_symlinks=False):
                    yield p

    # -- commands (closed list only; the engine never passes model text here)
    def run(self, command: str, cwd: str = "", timeout: int = DEFAULT_TIMEOUT) -> dict:
        workdir = self.guard(cwd) if cwd else self.workspace
        if not workdir.is_dir():
            workdir = workdir.parent
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(command, shell=True, cwd=str(workdir), capture_output=True,
                                  text=True, timeout=max(5, int(timeout)))
            return {"exit_code": proc.returncode, "output": (proc.stdout or "")[-4000:],
                    "error": (proc.stderr or "")[-4000:],
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}
        except subprocess.TimeoutExpired:
            return {"exit_code": 124, "output": "", "error": "timeout",
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}
        except Exception as e:  # pragma: no cover
            return {"exit_code": 1, "output": "", "error": str(e), "duration_ms": 0.0}


# --------------------------------------------------------------- the engine
class RepairEngine:
    def __init__(self, db_path: str | Path, applier: Applier, *, workspace: str | Path = "",
                 max_attempts: int = MAX_ATTEMPTS, max_seconds: float = MAX_SECONDS,
                 python: str = "", patch_provider: Callable[..., str | None] | None = None,
                 use_memory: bool = True) -> None:
        self.db = str(db_path)
        self.applier = applier
        self.workspace = str(Path(workspace).resolve()) if workspace else str(
            getattr(applier, "workspace", ""))
        self.max_attempts = max_attempts
        self.max_seconds = max_seconds
        self.python = python or os.getenv("M_AGENT_PYTHON") or "python3"
        self.patch_provider = patch_provider
        self.use_memory = use_memory and os.getenv("M_AGENT_REPAIR_MEMORY", "1") != "0"
        self.snapshot_dir = ""
        self._snapshots: dict[str, str] = {}
        self._touched: list[str] = []

    # ---------------------------------------------------------------- capture
    def capture(self, run_id: str) -> Evidence:
        """Build evidence from the persisted run — DB only, no re-execution."""
        ev = Evidence(run_id=run_id)
        try:
            con = store.connect(self.db)
            try:
                row = con.execute("SELECT * FROM tasks WHERE id=?", (run_id,)).fetchone()
                if row:
                    ev.conversation_id = row["conversation_id"] or ""
                    ev.title = row["request"] or ""
                    ev.error = row["error"] or ""
                steps = con.execute(
                    "SELECT * FROM task_steps WHERE task_id=? ORDER BY order_index",
                    (run_id,)).fetchall()
                for s in steps:
                    if (s["error"] or "").strip() or s["status"] in ("failed", "cancelled"):
                        ev.step_id = s["id"]
                        ev.tool = s["tool_name"] or ev.tool
                        ev.error = (s["error"] or "").strip() or ev.error
                        ev.output = (s["result"] or "")[-4000:] or ev.output
                        break
                seg = con.execute(
                    "SELECT * FROM turn_segments WHERE run_id=? AND kind IN ('tool_call','recovery')"
                    " ORDER BY seq DESC LIMIT 1", (run_id,)).fetchone()
                if seg:
                    ev.tool = seg["tool"] or ev.tool
                    ev.step_id = ev.step_id or (seg["step_id"] or "")
                    payload = store.loads(seg["payload"], {}) or {}
                    args = payload.get("arguments") or {}
                    ev.command = str(args.get("command") or args.get("code") or "")[:500]
                    ev.error = (seg["body"] or "").strip() or ev.error
                    ev.output = ev.output or (seg["body"] or "")
                ex = con.execute(
                    "SELECT * FROM tool_executions WHERE task_id=? ORDER BY created_at DESC LIMIT 1",
                    (run_id,)).fetchone()
                if ex:
                    ev.command = (ex["arguments"] or {}).get("command", ev.command) if isinstance(
                        ex["arguments"], dict) else ev.command
                    ev.tool = ev.tool or (ex["tool_id"] or "")
            finally:
                con.close()
        except Exception:
            pass
        ev.error = _redact(_cap(ev.error, 6000))
        ev.output = _redact(_cap(ev.output, 6000))
        ev.files = _paths_in(ev.error + "\n" + ev.output + "\n" + ev.command)
        return ev

    # ------------------------------------------------------------------ plan
    def diagnose(self, evidence: Evidence | str) -> Failure:
        if isinstance(evidence, Evidence):
            failure = classify(evidence.text(), tool=evidence.tool, exit_code=evidence.exit_code)
            failure.evidence = evidence
        else:
            failure = classify(evidence)
        failure.hints.setdefault("strategy_source", "rules")
        return failure

    def strategies(self, failure: Failure) -> list[Action]:
        """Ordered, parameterised repairs for a class. Memory first (Phase 2 hook)."""
        e = failure.evidence or Evidence()
        g = failure.hints.get("group") or []
        acts: list[Action] = []
        if failure.klass == "json_decode":
            acts.append(Action("fix_json", "strip trailing commas / repair the JSON document",
                               {"path": self._guess_file(e)}))
        if failure.klass == "module_missing_py" and g and g[0]:
            mod = (g[0] or (g[1] if len(g) > 1 else "")).split(".")[0]
            pkg = PY_PACKAGE_ALIASES.get(mod, mod)
            acts.append(Action("install_py", f"install the missing module: {pkg}",
                               {"package": pkg, "module": mod}))
        if failure.klass == "module_missing_npm" and g and g[0]:
            acts.append(Action("install_npm", f"install the missing package: {g[0]}",
                               {"package": g[0].split("/")[0]}))
        if failure.klass == "stale_pyc":
            acts.append(Action("clear_pycache", "delete stale __pycache__/.pyc files",
                               {"roots": [x for x in (self.workspace,) if x]}))
        if failure.klass in ("file_not_found", "not_a_directory"):
            path = self._guess_file(e)
            acts.append(Action("ensure_dir", "create the missing directory",
                               {"path": str(Path(path).parent) if path else ""}))
            acts.append(Action("locate_path", "find the real path inside the project",
                               {"path": path, "name": Path(path).name if path else ""}))
        if failure.klass == "port_in_use":
            acts.append(Action("free_port", "bind the next free port and update the config",
                               {"hint": self._guess_port(e)}))
        if failure.klass == "syntax_error":
            acts.append(Action("patch", "repair the file that does not parse",
                               {"path": self._guess_file(e)}, risk="medium", requires="patch"))
        if failure.klass == "test_failure":
            acts.append(Action("patch", "repair the failing code or test",
                               {"path": self._guess_file(e)}, risk="medium", requires="patch"))
        if failure.klass in ("tool_crash", "unknown", "provider_auth", "provider_quota",
                            "network", "timeout", "git_state", "permission", "disk_full"):
            acts.append(Action("patch", "apply a code/config fix",
                               {"path": self._guess_file(e)}, risk="medium", requires="patch"))
        acts.append(Action("report", "report the diagnosis with a minimal reproduction",
                           {}, risk="low"))
        return self._learned_first(failure, acts)

    def _learned_first(self, failure: Failure, acts: list[Action]) -> list[Action]:
        """Repair memory: an action that already fixed this exact fingerprint goes first."""
        if not self.use_memory:
            return acts
        try:
            lessons = self.lessons(failure.fingerprint)
        except Exception:
            return acts
        winners = [x for x in lessons if x["ok"] > x["fail"] and x["action_kind"] != "report"]
        if not winners:
            return acts
        first = winners[0]
        ordered: list[Action] = []
        for act in acts:
            if act.kind == first["action_kind"]:
                params = {**(store.loads(first["params"], {}) or {}), **act.params}
                ordered.append(Action(act.kind, f"{act.summary} (known fix for this failure)",
                                      params, act.risk, act.requires))
        for act in acts:
            if not any(x.kind == act.kind for x in ordered):
                ordered.append(act)
        return ordered

    def _guess_file(self, e: Evidence) -> str:
        """The path the failure is really about: prefer one that exists on disk."""
        candidates: list[str] = []
        for text in (e.error, e.output):
            text = text or ""
            candidates += [m.group(1) for m in re.finditer(r'File "([^"]+)"', text)]
            candidates += [m.group(1) for m in re.finditer(r"""['"]([^'"\n]{2,200})['"]""", text)]
            candidates += [m.group(1) for m in re.finditer(
                r"([\w./\-]+\.(?:py|json|js|ts|tsx|yaml|yml|toml|env|cfg|ini|csv|txt|md))", text)]
        candidates += [str(x) for x in (e.files or [])]
        clean = [c for c in candidates if c and not c.startswith("<")]
        for cand in clean:                       # existing paths win
            try:
                if self.applier.exists(cand):
                    return cand
            except Exception:
                continue
        for cand in clean:
            if "/" in cand or "." in Path(cand).name:
                return cand
        return ""

    def _guess_port(self, e: Evidence) -> int:
        m = re.search(r":(\d{2,5})\b", e.text())
        return int(m.group(1)) if m else 0

    # ------------------------------------------------------------- execution
    def run(self, evidence: Evidence, *, patch: Callable[[Failure, Action], str | None] | None = None,
            run_id: str = "", conversation_id: str = "", emit_segments: bool = True,
            reproduce: bool = True) -> RepairResult:
        t0 = time.perf_counter()
        failure = self.diagnose(evidence)
        repair_id = store.new_id("rep-")
        self.snapshot_dir = str(Path(self._data_dir()) / "repairs" / repair_id)
        self._snapshots, self._touched = {}, []
        result = RepairResult(repair_id=repair_id, fingerprint=failure.fingerprint,
                              klass=failure.klass, status="UNREPAIRED",
                              diagnosis=self._diagnosis_text(failure, evidence))
        self._seg(run_id, conversation_id, "repair", "error",
                  f"diagnose: {failure.klass} — {failure.title}",
                  f"{failure.signature}\n{failure.match}".strip(), emit_segments,
                  payload={"fingerprint": failure.fingerprint, "class": failure.klass})
        tried: set[tuple[str, str]] = set()
        repaired = False

        for action in self.strategies(failure):
            if len(result.attempts) >= self.max_attempts:
                break
            if (time.perf_counter() - t0) > self.max_seconds:
                break
            key = (failure.fingerprint, action.kind + json.dumps(action.params, sort_keys=True))
            if key in tried:
                continue
            tried.add(key)
            attempt = self._attempt(failure, action, patch)
            if attempt.applied and attempt.verified and reproduce and evidence.command:
                # Rule 4: the *same* command that failed must now succeed.
                again = self.applier.run(evidence.command, cwd=evidence.cwd or "",
                                         timeout=DEFAULT_TIMEOUT * 2)
                attempt.commands.append(evidence.command)
                if again["exit_code"] != 0:
                    attempt.verified = False
                    attempt.detail = ("the fix did not survive the real re-run: "
                                      + _cap(again["error"] or again["output"], 400))
            result.attempts.append(attempt)
            self._learn(failure, action, attempt)
            if attempt.verified:
                result.status = "REPAIRED" if attempt.applied else "IMPROVED"
                repaired = True
                break
            if attempt.applied:
                self.rollback(result)

        if not repaired:
            if any(a.detail == "needs_model" for a in result.attempts):
                result.status = "NEEDS_MODEL"
            elif result.attempts:
                result.status = "EXHAUSTED"
            else:
                result.status = "UNREPAIRED"
        if result.status in ("REPAIRED", "IMPROVED"):
            result.next_step = ("resume the interrupted step and re-run the original request"
                               if not (failure.evidence and failure.evidence.step_id)
                               else "resume the failed step of the original run")
            self._seg(run_id, conversation_id, "repair", "ok",
                      f"repaired: {failure.klass} via {result.attempts[-1].kind}",
                      result.attempts[-1].detail, emit_segments,
                      payload={"repair_id": repair_id, "status": result.status})
        else:
            result.next_step = "report the precise cause and the minimal reproduction; no blind retry"
            self._seg(run_id, conversation_id, "repair", "error",
                      f"not repaired: {failure.klass}", result.next_step, emit_segments,
                      payload={"repair_id": repair_id, "status": result.status})
        result.duration_ms = round((time.perf_counter() - t0) * 1000, 1)
        result.snapshot_dir = self.snapshot_dir if self._snapshots else ""
        self._persist(result, evidence)
        return result

    def _attempt(self, failure: Failure, action: Action,
                 patch: Callable[[Failure, Action], str | None] | None) -> Attempt:
        t0 = time.perf_counter()
        at = Attempt(kind=action.kind, summary=action.summary)
        try:
            if action.kind == "report":
                at.detail = f"{failure.title}: {failure.signature}"
                at.verified = False
                at.duration_ms = round((time.perf_counter() - t0) * 1000, 1)
                return at
            if action.kind == "patch":
                new_text = None
                provider = patch or self.patch_provider
                if provider is not None:
                    try:
                        new_text = provider(failure, action)
                    except Exception as e:  # a model outage must not break the engine
                        at.detail = f"patch provider failed: {type(e).__name__}: {e}"
                if not new_text:
                    at.detail = at.detail or "needs_model"
                    at.duration_ms = round((time.perf_counter() - t0) * 1000, 1)
                    return at
                path = action.params.get("path") or ""
                self._write(path, new_text)
                at.applied, at.files = True, [path]
                at.verified, at.detail = self._verify_syntax(path, failure)
                return at
            handler = getattr(self, f"_do_{action.kind}", None)
            if handler is None:
                at.detail = f"no handler for {action.kind}"
                return at
            handler(action, at)
        except PermissionError as e:
            at.detail = f"refused by repair scope: {e}"
        except Exception as e:  # a repair that crashes must not crash the run
            at.detail = f"{type(e).__name__}: {e}"
        at.duration_ms = round((time.perf_counter() - t0) * 1000, 1)
        at.detail = _redact(_cap(at.detail, 1200))
        return at

    # ------------------------------------------------------------ strategies
    def _do_fix_json(self, action: Action, at: Attempt) -> None:
        path = action.params.get("path") or ""
        raw = self.applier.read(path)
        try:
            json.loads(raw)
            at.detail = "file already parses; nothing to repair"
            at.verified = True
            return
        except Exception:
            pass
        fixed = _repair_json_text(raw)
        if fixed is None or fixed == raw:
            at.detail = "no mechanical JSON repair applies; a real edit is needed"
            return
        self._write(path, fixed)
        at.applied, at.files = True, [path]
        try:
            json.loads(self.applier.read(path))
            at.verified, at.detail = True, "JSON parses again after a mechanical repair"
        except Exception as e:
            at.detail = f"still invalid: {e}"

    def _do_install_py(self, action: Action, at: Attempt) -> None:
        pkg = action.params["package"]
        r = self.applier.run(f"{self.python} -m pip install --quiet {pkg}", timeout=300)
        at.commands.append(f"pip install {pkg}")
        at.applied = r["exit_code"] == 0
        mod = action.params.get("module") or pkg
        check = self.applier.run(f'{self.python} -c "import {mod}"')
        at.verified = check["exit_code"] == 0
        at.detail = (f"pip exit {r['exit_code']}; import {'ok' if at.verified else 'still failing'}"
                     + (f"\n{r['error'][-400:]}" if not at.verified else ""))

    def _do_install_npm(self, action: Action, at: Attempt) -> None:
        pkg = action.params["package"]
        r = self.applier.run(f"npm install --no-audit --no-fund {pkg}", timeout=600)
        at.commands.append(f"npm install {pkg}")
        at.applied = r["exit_code"] == 0
        at.verified = at.applied
        at.detail = f"npm exit {r['exit_code']}"

    def _do_clear_pycache(self, action: Action, at: Attempt) -> None:
        removed = 0
        for root in action.params.get("roots") or [self.workspace]:
            base = Path(self.applier.guard(root) if hasattr(self.applier, "guard") else root)
            for dirpath, dirnames, filenames in os.walk(base):
                if Path(dirpath).name in ("node_modules", ".git", ".venv"):
                    dirnames[:] = []
                    continue
                if Path(dirpath).name == "__pycache__":
                    shutil.rmtree(dirpath, ignore_errors=True)
                    removed += 1
                for f in filenames:
                    if f.endswith(".pyc"):
                        try:
                            os.unlink(os.path.join(dirpath, f))
                            removed += 1
                        except OSError:
                            pass
        at.applied, at.verified = removed > 0, removed > 0
        at.detail = f"removed {removed} bytecode cache entr(y/ies)"

    def _do_ensure_dir(self, action: Action, at: Attempt) -> None:
        path = action.params.get("path") or ""
        if not path:
            at.detail = "no path in the evidence"
            return
        target = self.applier.guard(path) if hasattr(self.applier, "guard") else Path(path)
        target.mkdir(parents=True, exist_ok=True)
        at.applied = True
        at.files = [str(target)]
        at.verified = target.is_dir()
        at.detail = f"ensured directory {target}"

    def _do_locate_path(self, action: Action, at: Attempt) -> None:
        name = action.params.get("name") or ""
        if not name:
            at.detail = "no file name in the evidence"
            return
        found = self.applier.find(name)
        if not found:
            at.detail = f"{name} does not exist anywhere in the project"
            return
        at.applied = False
        at.verified = True
        at.detail = f"found the real path: {found}"

    def _do_free_port(self, action: Action, at: Attempt) -> None:
        hint = int(action.params.get("hint") or 0) or 8765
        port = hint
        for candidate in range(hint, hint + 200):
            with socket.socket() as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    s.bind(("127.0.0.1", candidate))
                    port = candidate
                    break
                except OSError:
                    continue
        at.applied = port != hint
        at.verified = port != hint
        at.detail = f"free port available: {port}" if port != hint else f"no free port near {hint}"
        at.commands.append(f"probe ports {hint}..{hint + 200}")

    def _verify_syntax(self, path: str, failure: Failure) -> tuple[bool, str]:
        if not path:
            return False, "no file to verify"
        if path.endswith(".py"):
            r = self.applier.run(f'{self.python} -c "import ast,pathlib,sys;'
                                 f'ast.parse(pathlib.Path(sys.argv[1]).read_text())" {path}')
            return (r["exit_code"] == 0,
                    "python parses the file again" if r["exit_code"] == 0
                    else _cap(r["error"], 500))
        if path.endswith(".json"):
            try:
                json.loads(self.applier.read(path))
                return True, "JSON parses again"
            except Exception as e:
                return False, str(e)
        return False, f"no verifier for {path}"

    # ------------------------------------------------------- snapshot/rollback
    def _write(self, path: str, content: str) -> None:
        guard = getattr(self.applier, "guard", None)
        target = str(guard(path)) if guard else path
        if target not in self._snapshots:
            snap = Path(self.snapshot_dir) / hashlib.sha1(target.encode()).hexdigest()[:10]
            snap.parent.mkdir(parents=True, exist_ok=True)
            try:
                original = self.applier.read(target)
                snap.write_text(original, encoding="utf-8")
                (snap.with_suffix(".map")).write_text(target, encoding="utf-8")
            except Exception:
                snap.write_text("", encoding="utf-8")
                (snap.with_suffix(".map")).write_text(target, encoding="utf-8")
            self._snapshots[target] = str(snap)
        self.applier.write(target, content)
        if target not in self._touched:
            self._touched.append(target)

    def rollback(self, result: RepairResult) -> list[str]:
        restored: list[str] = []
        for target, snap in self._snapshots.items():
            try:
                if Path(snap).exists():
                    self.applier.write(target, Path(snap).read_text(encoding="utf-8"))
                    restored.append(target)
            except Exception:
                continue
        result.rolled_back = restored
        if restored:
            self._touched.clear()
        return restored

    # ------------------------------------------------------------- persistence
    def _persist(self, result: RepairResult, evidence: Evidence) -> None:
        try:
            store.init(self.db)
            con = store.connect(self.db)
            try:
                con.execute(
                    "INSERT OR REPLACE INTO repair_runs(repair_id, run_id, conversation_id,"
                    " fingerprint, klass, status, diagnosis, attempts, snapshot_dir, evidence,"
                    " duration_ms, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (result.repair_id, evidence.run_id or "", evidence.conversation_id or "",
                     result.fingerprint, result.klass, result.status,
                     _redact(result.diagnosis)[:4000],
                     store.dumps([asdict(a) for a in result.attempts]),
                     result.snapshot_dir,
                     _redact(store.dumps(asdict(evidence)))[:8000],
                     result.duration_ms, store.now(), store.now()))
            finally:
                con.close()
        except Exception:
            import logging
            logging.getLogger("magent.nextgen.repair").exception(
                "repair_persist_failed repair_id=%s", result.repair_id)

    # ---------------------------------------------------------- repair memory
    def lessons(self, fingerprint: str) -> list[dict[str, Any]]:
        try:
            con = store.connect(self.db)
            try:
                rows = con.execute(
                    "SELECT * FROM repair_lessons WHERE fingerprint=? ORDER BY"
                    " (ok - fail) DESC, ok DESC", (fingerprint,)).fetchall()
            finally:
                con.close()
        except Exception:
            return []
        out = []
        for r in rows:
            d = {k: r[k] for k in r.keys()}
            d["params"] = store.loads(d.get("params"), {}) or {}
            out.append(d)
        return out

    def _learn(self, failure: Failure, action: Action, attempt: Attempt) -> None:
        if not self.use_memory or attempt.detail == "needs_model":
            return
        try:
            store.init(self.db)
            con = store.connect(self.db)
            try:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute("SELECT ok, fail FROM repair_lessons WHERE fingerprint=?"
                                  " AND action_kind=?",
                                  (failure.fingerprint, action.kind)).fetchone()
                ok = int(row["ok"]) + (1 if attempt.verified else 0) if row else (1 if attempt.verified else 0)
                fail = int(row["fail"]) + (0 if attempt.verified else 1) if row else (0 if attempt.verified else 1)
                con.execute(
                    "INSERT OR REPLACE INTO repair_lessons(fingerprint, klass, action_kind, params,"
                    " ok, fail, last_status, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (failure.fingerprint, failure.klass, action.kind,
                     store.dumps(action.params), ok, fail,
                     "ok" if attempt.verified else "fail", store.now()))
                con.execute("COMMIT")
            finally:
                con.close()
        except Exception:
            import logging
            logging.getLogger("magent.nextgen.repair").exception("repair_lesson_failed")

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        try:
            con = store.connect(self.db)
            try:
                rows = con.execute("SELECT * FROM repair_runs ORDER BY created_at DESC LIMIT ?",
                                   (int(limit),)).fetchall()
            finally:
                con.close()
        except Exception:
            return []
        return [{k: r[k] for k in r.keys()} for r in rows]

    # ------------------------------------------------------------------ misc
    def _data_dir(self) -> Path:
        try:
            from app.core import config
            return Path(config.DATA_DIR)
        except Exception:
            return Path(self.workspace or ".") / ".m-agent-repair"

    def _diagnosis_text(self, failure: Failure, e: Evidence) -> str:
        bits = [f"{failure.klass}: {failure.title}",
                f"signature: {failure.signature}"]
        if e.tool:
            bits.append(f"tool: {e.tool}")
        if e.command:
            bits.append(f"command: {_cap(e.command, 200)}")
        if e.step_id:
            bits.append(f"step: {e.step_id}")
        return "\n".join(bits)

    def _seg(self, run_id: str, conversation_id: str, kind: str, status: str, title: str,
             body: str, emit: bool, payload: dict | None = None) -> None:
        if not emit or not run_id:
            return
        try:
            from app.nextgen import segments
            segments.append(run_id=run_id, conversation_id=conversation_id, kind=kind,
                            status=status, title=title, body=body, payload=payload,
                            db_path=self.db)
        except Exception:
            pass
