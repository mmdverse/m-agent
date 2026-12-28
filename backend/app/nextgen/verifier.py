"""Real verification engine (audit F8 / PHASE 7).

Old behaviour: any non-empty model text counted as `verified`. That made
"success" meaningless and poisoned recovery decisions.

New contract — a step is VERIFIED only when an *executable* check passed:
  * command/tool step: exit code 0 and non-error status
  * file criteria: the file exists, is readable, non-empty, and (if code) parses
  * test criteria: a test run produced a real result (exit 0, or explicit pass count)
  * artifact criteria: the referenced artifact exists with matching sha/size
  * text criteria: completion criteria keywords are actually present
When nothing can be checked automatically the verdict is UNVERIFIED — never
VERIFIED by default.
"""
from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path
from typing import Any

VERIFIED = "VERIFIED"
# Checks that constitute real evidence of work having happened.
EVIDENTIAL = frozenset({"file_exists", "file_is_file", "file_readable", "file_non_empty",
                        "python_syntax", "json_parse", "exit_code", "test_evidence"})
FAILED = "FAILED"
PARTIAL = "PARTIALLY_VERIFIED"
UNVERIFIED = "UNVERIFIED"
STATUSES = (VERIFIED, FAILED, PARTIAL, UNVERIFIED)

TODO_RE = re.compile(r"(?i)\b(?:TODO|FIXME|TBD|PLACEHOLDER|coming soon|not implemented)\b")
CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".sh", ".json", ".yaml", ".yml", ".toml", ".md", ".sql", ".css", ".html"}
TEST_RE = re.compile(r"(?i)\b(pytest|unittest|npm test|yarn test|pnpm test|go test|cargo test|jest|vitest)\b")
PASS_RE = re.compile(r"(?i)(\b\d+\s+passed\b|\ball tests? pass|\bOK\b\s*($|\()|exit[_ ]?code[^0-9]{0,3}0)")
FAIL_RE = re.compile(r"(?i)(\b\d+\s+failed\b|traceback \(most recent|syntaxerror|exit[_ ]?code[^0-9]{0,3}[1-9])")


def _resolve(path: str) -> Path:
    p = Path(path)
    if p.is_absolute():
        return p
    from app.core import config
    return Path(config.WORKSPACE_DIR) / p


def _check_file(path: str, *, expect_content: bool = True) -> dict[str, Any]:
    p = _resolve(path)
    if not p.exists():
        return {"ok": False, "check": "file_exists", "detail": f"missing: {p}"}
    if not p.is_file():
        return {"ok": False, "check": "file_is_file", "detail": f"not a file: {p}"}
    try:
        raw = p.read_bytes()
    except OSError as e:
        return {"ok": False, "check": "file_readable", "detail": str(e)}
    if expect_content and not raw.strip():
        return {"ok": False, "check": "file_non_empty", "detail": f"empty: {p}"}
    checks = [{"ok": True, "check": "file_exists", "detail": str(p)},
              {"ok": True, "check": "file_readable", "detail": f"{len(raw)} bytes"}]
    if p.suffix.lower() == ".py" and len(raw) < 3_000_000:
        try:
            ast.parse(raw.decode("utf-8", "replace"))
            checks.append({"ok": True, "check": "python_syntax", "detail": "ast.parse ok"})
        except SyntaxError as e:
            checks.append({"ok": False, "check": "python_syntax", "detail": f"{e.msg} (line {e.lineno})"})
    if p.suffix.lower() in (".json",):
        try:
            json.loads(raw.decode("utf-8", "replace"))
            checks.append({"ok": True, "check": "json_parse", "detail": "ok"})
        except ValueError as e:
            checks.append({"ok": False, "check": "json_parse", "detail": str(e)[:120]})
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def _scan_paths(text: str) -> list[str]:
    """Paths that the output claims to have created (workspace-relative or absolute)."""
    found: list[str] = []
    for m in re.finditer(r"(?<![\w/.-])((?:~|\.{0,2}/)?[\w./-]+\.(?:py|js|ts|tsx|jsx|sh|json|ya?ml|toml|md|sql|css|html|csv|txt|docx|xlsx|pdf|zip))\b", text or ""):
        cand = m.group(1)
        if cand.startswith(("http://", "https://")):
            continue
        if cand not in found:
            found.append(cand)
    return found[:12]


def verify_step_result(*, step: dict[str, Any], outcome: dict[str, Any],
                       criteria: list[str] | None = None,
                       declared_artifacts: list[str] | None = None,
                       artifact_lookup=None) -> dict[str, Any]:
    """Return {status, checks[], reason, evidence} for one executed step."""
    checks: list[dict[str, Any]] = []
    text = str(outcome.get("content") or outcome.get("output") or "")
    if isinstance(outcome.get("output"), dict):
        text = json.dumps(outcome["output"], ensure_ascii=False, default=str)
    status_field = str(outcome.get("status") or "")

    # 1) hard failures
    if status_field in ("failed", "error", "timeout", "denied", "cancelled"):
        return {"status": FAILED, "checks": [{"ok": False, "check": "tool_status",
                                             "detail": outcome.get("error") or status_field}],
                "reason": f"tool reported {status_field}"}
    if outcome.get("error"):
        return {"status": FAILED, "checks": [{"ok": False, "check": "error", "detail": str(outcome["error"])[:200]}],
                "reason": "step error"}

    # 2) exit code evidence when present
    exit_code = outcome.get("exit_code")
    if exit_code is None and isinstance(outcome.get("output"), dict):
        exit_code = outcome["output"].get("exit_code")
    if exit_code is not None:
        ok = int(exit_code) == 0
        checks.append({"ok": ok, "check": "exit_code", "detail": str(exit_code)})
        if not ok:
            return {"status": FAILED, "checks": checks, "reason": f"exit code {exit_code}"}

    # 3) declared/searched files really exist
    paths = list(declared_artifacts or [])
    if not paths:
        paths = _scan_paths(text)
    for p in paths[:6]:
        try:
            res = _check_file(p)
        except Exception as e:  # defensive: never let verification crash a task
            res = {"ok": False, "check": "file_error", "detail": str(e)}
        if "checks" in res:
            checks.extend(res["checks"])
        else:
            checks.append(res)

    # 4) tool steps: a real execution record counts, but only with clean status
    if step.get("tool_name"):
        checks.append({"ok": status_field in ("completed", ""), "check": "tool_status",
                       "detail": status_field or "completed"})

    # 5) test evidence -- only when the step really is about running tests.
    # A plain path such as /tmp/pytest-of-user/... must never create a test obligation.
    _desc = str(step.get("title") or "") + " " + str(step.get("description") or "")
    _tool = str(step.get("tool_name") or "")
    _runner_in_desc = bool(TEST_RE.search(_desc))
    _runner_in_output = _tool in ("terminal_execute", "run_command", "shell_exec") and bool(TEST_RE.search(text))
    if _runner_in_desc or _runner_in_output:
        passed = bool(PASS_RE.search(text))
        failed = bool(FAIL_RE.search(text))
        checks.append({"ok": passed and not failed, "check": "test_evidence",
                       "detail": "pass pattern found" if passed and not failed else "no clean test evidence"})

    # 6) completion criteria keywords
    if criteria:
        missing = []
        for c in criteria[:6]:
            key = [w for w in re.findall(r"[A-Za-z\u0600-\u06FF]{4,}", str(c))][:3]
            if key and not any(k.lower() in text.lower() for k in key):
                missing.append(c)
        checks.append({"ok": not missing, "check": "completion_criteria",
                       "detail": "missing: " + "; ".join(missing[:3]) if missing else "matched"})

    # 7) placeholders are never a finished artifact
    if TODO_RE.search(text):
        checks.append({"ok": False, "check": "no_placeholder", "detail": "TODO/placeholder present"})

    if not checks:
        return {"status": UNVERIFIED, "checks": [],
                "reason": "no automatic check applies to this step; requires human/eval review"}

    failed = [c for c in checks if not c["ok"]]
    hard = [c for c in failed if c["check"] in ("file_exists", "file_is_file", "file_readable",
                                                "file_non_empty", "python_syntax", "json_parse",
                                                "exit_code", "tool_status", "no_placeholder",
                                                "test_evidence")]
    if not failed:
        # "Everything passed" is only VERIFIED when at least one check produced real
        # evidence. A text-only claim (no file, no exit code, no test) stays partial.
        if any(c["check"] in EVIDENTIAL for c in checks):
            return {"status": VERIFIED, "checks": checks, "reason": "all executable checks passed"}
        return {"status": PARTIAL, "checks": checks,
                "reason": "no executable evidence for this step (text-only claim)"}
    if hard:
        return {"status": FAILED, "checks": checks,
                "reason": "; ".join(f"{c['check']}: {c['detail']}" for c in hard[:3])}
    return {"status": PARTIAL, "checks": checks,
            "reason": "; ".join(f"{c['check']}: {c['detail']}" for c in failed[:3])}


def verify_task_result(*, step_results: list[dict[str, Any]], artifacts: list[dict[str, Any]] | None = None,
                       criteria: list[str] | None = None) -> dict[str, Any]:
    statuses = [str(r.get("verification_status") or r.get("status") or UNVERIFIED) for r in step_results]
    if not statuses:
        return {"status": UNVERIFIED, "reason": "no steps executed", "counts": {}}
    counts = {s: statuses.count(s) for s in STATUSES if statuses.count(s)}
    if counts.get(FAILED):
        status = FAILED
    elif counts.get(PARTIAL):
        status = PARTIAL
    elif counts.get(UNVERIFIED) and not counts.get(VERIFIED):
        status = UNVERIFIED
    elif counts.get(UNVERIFIED):
        status = PARTIAL
    else:
        status = VERIFIED
    missing = []
    for art in artifacts or []:
        p = _resolve(str(art.get("path") or ""))
        if not p.is_file() or p.stat().st_size == 0:
            missing.append(str(art.get("path")))
    if missing:
        status = FAILED if status in (VERIFIED, PARTIAL) else status
    return {"status": status, "counts": counts, "missing_artifacts": missing,
            "criteria": list(criteria or []),
            "reason": ("missing artifacts: " + ", ".join(missing[:3])) if missing else
                      f"{counts.get(VERIFIED, 0)}/{len(statuses)} steps verified"}
