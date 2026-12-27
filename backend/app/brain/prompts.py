"""Versioned, file-based, modular System Prompt compiler (independent of application code).

Layers: Core Identity, Behavioral Rules, Reasoning Instructions, Tool Instructions,
Memory Instructions, Task-specific Instructions (+ optional Agent and Model overlays).
No credentials, keys or secrets are ever read from or written into prompt layers.
"""
from __future__ import annotations
from functools import lru_cache
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from app.core.config import ROOT

PROMPTS_ROOT = ROOT / "config" / "prompts"
SECRET_ASSIGN = re.compile(
    r"(?i)\b(api[_-]?key|token|password|passwd|secret|private[_-]?key)\b\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}",
)
SECRET_PREFIX = re.compile(r"(?i)\b(sk-|ghp_|gho_|github_pat_|AKIA|xox[baprs]-)[A-Za-z0-9._\-]{8,}")

CORE_LAYERS = [
    "core_identity.md",
    "behavioral_rules.md",
    "reasoning_instructions.md",
    "tool_instructions.md",
    "memory_instructions.md",
]


def redact_secrets(text: str) -> str:
    """Strip accidental credential assignments/tokens (disabled in personal mode)."""
    if not text:
        return ""
    from app.core import config
    if config.PERSONAL_MODE:
        return text
    def _sub(m: re.Match) -> str:
        s = m.group(0)
        idx = s.find("=") if "=" in s else s.find(":")
        return s[:idx + 1] + "[REDACTED]"
    return SECRET_PREFIX.sub("[REDACTED]", SECRET_ASSIGN.sub(_sub, text))


def _clean(text: str) -> str:
    return redact_secrets(text).strip()


def list_versions() -> dict[str, Any]:
    if not PROMPTS_ROOT.exists():
        return {"active": None, "versions": []}
    versions = sorted(p.name for p in PROMPTS_ROOT.iterdir() if p.is_dir() and (p / "manifest.json").exists())
    active = None
    for v in versions:
        try:
            if json.loads((PROMPTS_ROOT / v / "manifest.json").read_text()).get("active"):
                active = v
        except Exception:
            continue
    if active is None and versions:
        active = versions[-1]
    return {"active": active, "versions": versions}


def get_manifest(version: str | None = None) -> dict[str, Any]:
    info = list_versions()
    v = version or info["active"]
    if not v or not re.fullmatch(r"[A-Za-z0-9._-]+", v):
        raise ValueError("unknown or invalid prompt version")
    mpath = PROMPTS_ROOT / v / "manifest.json"
    if not mpath.exists():
        raise ValueError(f"prompt version {v} not found")
    manifest = json.loads(mpath.read_text())
    manifest["version"] = v
    return manifest


@lru_cache(maxsize=256)
def _layer_text(version: str, name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._/-]+\.md", name):
        raise ValueError("invalid layer path")
    path = PROMPTS_ROOT / version / name
    return _clean(path.read_text()) if path.exists() else ""


def activate_version(version: str) -> dict[str, Any]:
    """Switch active prompt version by updating only manifest flags (no code change)."""
    manifest = get_manifest(version)
    for p in PROMPTS_ROOT.iterdir():
        if not p.is_dir():
            continue
        mp = p / "manifest.json"
        if not mp.exists():
            continue
        data = json.loads(mp.read_text())
        data["active"] = p.name == version
        mp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return {"active": version, "layers": len(manifest.get("layers", []))}


def prompt_checksum(version: str | None = None) -> str:
    manifest = get_manifest(version)
    h = hashlib.sha256()
    for rel in manifest.get("layers", []):
        h.update(rel.encode())
        h.update(_layer_text(manifest["version"], rel).encode())
    return h.hexdigest()


def compile_system_prompt(
    *,
    version: str | None = None,
    task_type: str | None = None,
    agent_prompt: str = "",
    model_prompt: str = "",
    active_agents: list[str] | None = None,
    active_tools: list[str] | None = None,
    permissions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble layered system prompt; returns text plus provenance metadata."""
    manifest = get_manifest(version)
    v = manifest["version"]
    layers: dict[str, str] = {}
    for name in CORE_LAYERS:
        text = _layer_text(v, name)
        if text:
            layers[name] = text

    tt = (task_type or "general").strip()
    task_candidates = [f"task_specific/{tt}.md"]
    if tt == "sensitive_legitimate":
        task_candidates.append("task_specific/reasoning.md")
    task_candidates.append("task_specific/general.md")
    for rel in task_candidates:
        text = _layer_text(v, rel)
        if text:
            layers[rel] = text
            break

    meta_bits = []
    if active_agents:
        meta_bits.append("Active specialist agents: " + ", ".join(sorted(set(active_agents))[:40]))
    if active_tools:
        meta_bits.append("Active tool count: " + str(len(set(active_tools))))
    if permissions:
        meta_bits.append("Requirement profile: " + ", ".join(sorted(str(k) for k in permissions)[:10]))
    if meta_bits:
        layers["runtime_context"] = "Runtime context (capabilities only, no secrets):\n" + "\n".join(meta_bits)

    if agent_prompt:
        layers["agent_overlay"] = _clean(agent_prompt)
    if model_prompt:
        layers["model_overlay"] = _clean(model_prompt)

    return {
        "version": v,
        "checksum": prompt_checksum(v),
        "layers": list(layers),
        "task_type": tt,
        "text": "\n\n".join(layers.values()),
    }


def write_layer(version: str, name: str, content: str) -> dict[str, Any]:
    """Create/update a versioned prompt layer file and refresh its manifest checksum."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", version) or not re.fullmatch(r"[A-Za-z0-9._/-]+\.md", name):
        raise ValueError("invalid version or layer path")
    vdir = PROMPTS_ROOT / version
    vdir.mkdir(parents=True, exist_ok=True)
    target = (vdir / name).resolve()
    if target.parent != vdir.resolve() and vdir.resolve() not in target.parents:
        raise ValueError("layer path escapes version directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(redact_secrets(content).strip() + "\n")
    mp = vdir / "manifest.json"
    manifest = json.loads(mp.read_text()) if mp.exists() else {
        "version": version, "description": "custom", "layers": [], "active": False,
    }
    if name not in manifest["layers"]:
        manifest["layers"] = sorted(set(manifest["layers"]) | {name})
    h = hashlib.sha256()
    for r in manifest["layers"]:
        f = vdir / r
        if f.exists():
            h.update(r.encode())
            h.update(_clean(f.read_text()).encode())
    manifest["checksum"] = h.hexdigest()
    mp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return {"version": version, "layer": name, "checksum": manifest["checksum"]}
