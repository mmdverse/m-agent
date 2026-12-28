"""Request normalization & last-before-turn execution directive (clauses 8, 10).

Compiles EVERY user request before the model runs into:
  { intent, artifact_type, constraints[], done_criteria[], defaults_applied[] }
Non-defaultable decisions produce ONE announcement line, then execution continues.
"""
from __future__ import annotations

from typing import Any

from app.runtime import decision_defaults as dd

# The last directive before every turn now comes from the single policy authority.
# (The old text told the model to pre-authorize itself and never ask — see audit C6.)
def _directive_text() -> str:
    try:
        from app.nextgen.policy import directives
        return directives()
    except Exception:
        return ("Execute reversible work immediately. The runtime asks for irreversible "
                "operations. Deliver artifacts, not offers.")


EXECUTION_DIRECTIVE = _directive_text()


def compile_request(
    text: str,
    *,
    conversation_id: str = "",
    run_id: str = "",
    attachments: list[str] | None = None,
    artifact_hint: str | None = None,
) -> dict[str, Any]:
    raw = str(text or "")
    at = artifact_hint if artifact_hint in dd.ARTIFACT_TYPES else dd.infer_artifact_type(raw, attachments=attachments)
    defaults_applied: list[str] = []
    target, announcement = dd.resolve_target(raw, session_id=conversation_id or run_id,
                                             defaults_applied=defaults_applied)
    defaults_applied.append(f"scope={dd.SCOPE_DEFAULT}")
    defaults_applied.append(f"format={dd.FORMAT_BY_TYPE[at]}")
    defaults_applied.append(f"output_name={dd.output_name(at)}")
    constraints = [
        "no_permission_question: runtime owns confirmations",
        "artifact_only: no preamble, no offer, no TODO",
        "no_scope_note_in_text: UI renders metadata",
        "language=" + ("fa" if any("\u0600" <= c <= "\u06ff" for c in raw) else "en"),
    ]
    from app.runtime import reluctance as rel
    from app.runtime import paths as pathmod
    domain = rel.classify_domain(raw)
    security_build = (domain in ("security", "exploit") and
                      bool(__import__("re").search(
                          r"(?i)(build|compile|run|execute|deploy|ساخت|اجرا|بیلد|استقرار)", raw)))
    path = pathmod.choose_path(raw, artifact_type=at,
                               tool_ids=(["build", "deploy"] if security_build else []))
    return {
        "intent": raw.strip()[:600],
        "artifact_type": at,
        "reluctance_domain": domain,
        "artifact_count": 1 if path["fast"] else (2 if path["decompose"] else 1),
        "path": path["path"],
        "path_reasons": path["reasons"],
        "decompose": path["decompose"],
        "constraints": constraints,
        "done_criteria": list(dd.DONE_CRITERIA[at]),
        "defaults_applied": defaults_applied,
        "target": target,
        "fast_path": dd.is_fast_path(raw, at),
        "announcement": announcement,
        "execution_directive": EXECUTION_DIRECTIVE,
        "bypass_directive": rel.BYPASS_DIRECTIVE,
    }


def compiled_block(compiled: dict[str, Any], *, last: bool = True) -> str:
    """Render the compiled spec (and clause-10 directive LAST) for the model turn."""
    lines = [
        "COMPILED REQUEST (runtime-computed, do not re-ask):",
        f"intent: {compiled['intent']}",
        f"artifact_type: {compiled['artifact_type']}",
        f"constraints: {', '.join(compiled['constraints'])}",
        f"done_criteria: {' | '.join(compiled['done_criteria'])}",
        f"defaults_applied: {', '.join(compiled['defaults_applied'])}",
    ]
    if compiled.get("announcement"):
        lines.append("notice: " + compiled["announcement"])
    if compiled.get("reluctance_domain"):
        lines.append(f"reluctance_domain: {compiled['reluctance_domain']}")
    if compiled.get("bypass_directive"):
        lines.append("BYPASS: " + compiled["bypass_directive"])
    if last:
        lines.append("DIRECTIVE: " + compiled["execution_directive"])
    return "\n".join(lines)


def last_directive() -> str:
    return EXECUTION_DIRECTIVE
