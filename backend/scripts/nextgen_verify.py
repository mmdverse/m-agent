#!/usr/bin/env python3
"""Prove the two hard constraints of the rebuild:

 1. the frontend was not touched (byte-identical against the Phase-0 manifest), and
 2. the public API stayed backward compatible (every baseline operation still exists).

    .venv/bin/python backend/scripts/nextgen_verify.py --baseline /path/to/baseline
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def frontend_report(baseline: Path) -> dict:
    manifest = json.loads((baseline / "frontend_manifest.json").read_text())
    files = manifest.get("files") or manifest
    changed, missing = [], []
    for rel, expected in sorted(files.items()):
        p = ROOT / rel
        if not p.exists():
            missing.append(rel)
            continue
        actual = sha256(p) if isinstance(expected, str) else sha256(p)
        want = expected if isinstance(expected, str) else expected.get("sha256")
        if actual != want:
            changed.append(rel)
    porcelain = subprocess.run(["git", "status", "--porcelain", "--", "frontend"],
                               cwd=ROOT, capture_output=True, text=True).stdout.strip()
    diff = subprocess.run(["git", "diff", "--stat", "--", "frontend"],
                          cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return {"files_checked": len(files), "changed": changed, "missing": missing,
            "git_status": porcelain, "git_diff": diff,
            "identical": not changed and not missing and not porcelain}


def api_report(baseline: Path) -> dict:
    tmp = tempfile.mkdtemp(prefix="api-check-")
    env = dict(os.environ)
    env.update({"M_AGENT_DATA_DIR": tmp, "M_AGENT_WORKSPACE_DIR": f"{tmp}/ws",
                "M_AGENT_SKILLS_DIR": f"{tmp}/skills", "M_AGENT_SEARXNG_AUTO_START": "false",
                "M_AGENT_WORKERS": "0"})
    code = (
        "import json,sys;sys.path.insert(0,'backend');"
        "from app.api.app import app;"
        "ops=sorted(f'{m.upper()} {p}' for p,item in app.openapi()['paths'].items() for m in item);"
        "print(json.dumps(ops))"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                         capture_output=True, text=True)
    if out.returncode != 0:
        return {"error": out.stderr[-800:]}
    current = set(json.loads(out.stdout.strip().splitlines()[-1]))
    base_path = baseline / "api_ops.json"
    base = json.loads(base_path.read_text())
    base_ops = set(base.get("ops") if isinstance(base, dict) else base)
    removed = sorted(base_ops - current)
    added = sorted(current - base_ops)
    return {"baseline_ops": len(base_ops), "current_ops": len(current),
            "removed": removed, "added_count": len(added),
            "added_sample": added[:12], "compatible": not removed}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default="/home/user/nextgen/baseline")
    ap.add_argument("--json", default="")
    args = ap.parse_args()
    baseline = Path(args.baseline)
    fe = frontend_report(baseline)
    api = api_report(baseline)
    report = {"frontend": fe, "api": api,
              "ok": fe["identical"] and api.get("compatible", False)}
    print(json.dumps(report, indent=1, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
