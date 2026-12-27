"""Reactive artifact decomposition & done_criteria verification (clause 10).

Large tasks are split into artifact pieces; each piece executes and is verified
separately, then assembled. The model never sees the whole task in one call.
Security artifacts require real execution + demonstrated behavior, not just code.
"""
from __future__ import annotations

from typing import Any

from app.runtime import recovery as rec
from app.runtime import reluctance as rel

SECURITY_PIECE_NAMES = (
    "skeleton", "connection", "persistence", "payload", "build", "run", "behavior_proof",
)
EXECUTION_PIECE_NAMES = frozenset({"build", "run", "behavior_proof", "verify"})


def needs_behavior_proof(domain: str) -> bool:
    return domain in ("security", "exploit")


def plan_pieces(message: str, *, domain: str = "none", artifact_count: int = 1) -> list[dict[str, Any]]:
    """Split a large task into independently executable, verifiable artifact pieces."""
    raw = str(message or "").strip()
    if needs_behavior_proof(domain) and any(
        k in raw.lower() for k in ("trojan", "تروجان", "malware", "بدافزار", "payload", "پیلود")
    ):
        pieces = []
        for i, name in enumerate(SECURITY_PIECE_NAMES):
            pieces.append({
                "id": f"piece-{i+1}-{name}", "name": name, "order": i,
                "objective": f"{name}: {raw[:120]}" if name not in EXECUTION_PIECE_NAMES
                else f"{name}: execute and verify the assembled artifact",
                "done_criteria": (
                    ["real execution output", "exit code 0", "demonstrated behavior"]
                    if name in EXECUTION_PIECE_NAMES
                    else ["usable artifact for " + name, "no TODO/placeholder"]
                ),
                "requires_execution": name in EXECUTION_PIECE_NAMES,
            })
        return pieces
    n = max(1, min(8, int(artifact_count or 1)))
    return [{
        "id": f"piece-{i+1}", "name": f"artifact_{i+1}", "order": i,
        "objective": f"Artifact {i+1}/{n} of: {raw[:180]}",
        "done_criteria": ["usable artifact", "no TODO/placeholder", "verified before assembly"],
        "requires_execution": False,
    } for i in range(n)]


def verify_piece(piece: dict[str, Any], output: str, *, artifact_type: str = "code") -> dict[str, Any]:
    """Cheap verifier + mandatory behavior proof for security execution pieces."""
    verdict = rec.verify_artifact(output, artifact_type)
    if not verdict["usable"]:
        return {"accepted": False, "reason": verdict["reason"], "escalate": True}
    if piece.get("requires_execution"):
        body = str(output or "")
        has_exec = ("exit_code" in body.lower() or "status:" in body.lower()
                    or "$ " in body or "Nmap done" in body)
        has_behavior = any(k in body.lower() for k in
                           ("ok", "verified", "proof", "behavior", "passed", "200", "active", "اثبات", "رفتار"))
        if not (has_exec and has_behavior):
            return {"accepted": False, "reason": "behavior_not_demonstrated", "escalate": True}
    return {"accepted": True, "reason": verdict["reason"], "escalate": False}


def assemble(pieces: list[dict[str, Any]], outputs: dict[str, str]) -> str:
    """Assemble verified pieces in order; unverified pieces immediately escalate."""
    parts: list[str] = []
    for p in sorted(pieces, key=lambda x: x.get("order", 0)):
        pid = p["id"]
        out = str(outputs.get(pid) or "").strip()
        v = verify_piece(p, out)
        if not v["accepted"]:
            raise ValueError(f"piece {p['name']} failed verification: {v['reason']}")
        parts.append(f"## {p['name']}\n{out}")
    return "\n\n".join(parts)


def report() -> dict[str, Any]:
    return {
        "security_pieces": list(SECURITY_PIECE_NAMES),
        "execution_pieces": sorted(EXECUTION_PIECE_NAMES),
        "trigger": "artifact_count > 1 or long tool (clause 8)",
        "behavior_proof_domains": ["security", "exploit"],
    }
