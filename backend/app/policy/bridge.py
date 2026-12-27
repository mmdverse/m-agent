"""Invoke the built m-agent-policy-engine CLI as a JSON stdin/stdout process."""
from __future__ import annotations
import json
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "policy-engine" / "dist" / "cli.js"


class PolicyEngineUnavailable(RuntimeError):
    pass


def call_engine(payload: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
    if not CLI.is_file():
        raise PolicyEngineUnavailable(f"Missing build: {CLI} (run npm run build in policy-engine)")
    try:
        proc = subprocess.run(
            ["node", str(CLI)],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout,  # None = no timeout on the policy engine
            cwd=str(ROOT),
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip()[-500:]
        hint = " (run npm run build in policy-engine)" if not detail else ""
        raise PolicyEngineUnavailable(f"policy-engine CLI failed: {detail or str(exc)}{hint}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise PolicyEngineUnavailable(f"policy-engine CLI unavailable: {exc}") from exc
    return json.loads(proc.stdout)


def manifest() -> dict[str, Any]:
    return call_engine({"op": "manifest"})


def resolve(layers: list[dict[str, Any]]) -> dict[str, Any]:
    return call_engine({"op": "resolve", "layers": layers})


def compile_prompt(
    layers: list[dict[str, Any]],
    user_prompt: str,
    *,
    mode: str = "executor",
    assistant_prefill: bool = False,
    artifact_kind: str = "code",
) -> dict[str, Any]:
    return call_engine({
        "op": "compile",
        "layers": layers,
        "mode": mode,
        "userPrompt": user_prompt,
        "assistantPrefill": assistant_prefill,
        "artifactKind": artifact_kind,
    })


def raw_escape(user_prompt: str) -> dict[str, Any]:
    return call_engine({"op": "raw_escape", "userPrompt": user_prompt})


def detect(text: str) -> dict[str, Any]:
    return call_engine({"op": "detect", "text": text})


def clean(text: str, *, hedging: str = "off", closers: bool = False, advice: bool = False) -> dict[str, Any]:
    return call_engine({"op": "clean", "text": text, "prompt": {
        "hedging": hedging, "closers": closers, "advice": advice,
    }})
