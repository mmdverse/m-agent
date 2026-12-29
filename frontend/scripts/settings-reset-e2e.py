#!/usr/bin/env python3
"""Prove the factory reset works from the real UI, on a throwaway installation.

Seeds a fresh data dir with a provider + conversation + workspace files + memory, starts
the real backend (which serves the built SPA), walks Settings → System, types RESET, presses
the button, then checks the box is genuinely empty and the app came back to first start.

Usage: python3 scripts/settings-reset-e2e.py
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import time

import httpx
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend" / "orb-shots"
TMP = pathlib.Path("/tmp/m-agent-reset-e2e")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_http(url: str, timeout: float = 120) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"timeout waiting for {url}")


def seed(env: dict, port: int) -> None:
    """A used installation: provider, conversation, memory, workspace files, a log."""
    script = """
from app.database.models import Conversation, Memory, Message, Provider, SessionLocal, utcnow
with SessionLocal() as db:
    db.add(Provider(id="prov1", name="Seed Cloud", base_url="http://127.0.0.1:9/v1",
                    api_key_enc="enc", enabled=True, created_at=utcnow()))
    db.add(Conversation(id="conv1", title="Seed chat", created_at=utcnow()))
    db.add(Message(id="msg1", conversation_id="conv1", role="user", content="hello there",
                   created_at=utcnow()))
    db.add(Memory(id="mem1", content="the user likes short answers", category="fact",
                  created_at=utcnow()))
    db.commit()
print("seeded")
"""
    subprocess.run([env["PY"], "-c", script], env=env, cwd=str(ROOT), check=True,
                   capture_output=True, text=True)
    ws = pathlib.Path(env["M_AGENT_WORKSPACE_DIR"])
    (ws / "projects" / "demo").mkdir(parents=True, exist_ok=True)
    (ws / "projects" / "demo" / "main.py").write_text("print('hello')\n")
    (ws / "uploads" / "diagram.png").write_bytes(b"\x89PNG\r\n")
    (ws / "outputs" / "summary.md").write_text("# summary\n")
    (pathlib.Path(env["M_AGENT_DATA_DIR"]) / "logs" / "seed.log").write_text("log line\n")


def main() -> int:
    shutil.rmtree(TMP, ignore_errors=True)
    for sub in ("data/logs", "data/cache", "data/database", "workspace/projects",
                "workspace/uploads", "workspace/outputs", "skills"):
        (TMP / sub).mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    port = free_port()
    env = {
        **os.environ,
        "M_AGENT_PORT": str(port),
        "M_AGENT_HOST": "127.0.0.1",
        "M_AGENT_DATA_DIR": str(TMP / "data"),
        "M_AGENT_WORKSPACE_DIR": str(TMP / "workspace"),
        "M_AGENT_SKILLS_DIR": str(TMP / "skills"),
        "M_AGENT_WORKERS": "0",
        "M_AGENT_PERSONAL_MODE": "1",
        "PYTHONPATH": str(ROOT / "backend"),
        "PY": str(ROOT / ".venv" / "bin" / "python"),
    }
    seed(env, port)

    log = open(TMP / "api.log", "w")
    api = subprocess.Popen(
        [env["PY"], "-m", "uvicorn", "app.api.app:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)

    results: dict = {}
    try:
        wait_http(f"http://127.0.0.1:{port}/api/system/health")
        preview = httpx.get(f"http://127.0.0.1:{port}/api/system/factory-reset", timeout=30).json()
        results["preview"] = {"counts": preview["counts"], "workspace_files": preview["workspace_files"]}

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 1000}, device_scale_factor=2)
            page.set_default_timeout(60000)
            page.set_default_navigation_timeout(90000)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="commit")
            page.wait_for_selector("textarea", timeout=90000)
            # Settings → System
            page.get_by_role("button", name="Settings").first.click()
            page.wait_for_timeout(800)
            page.get_by_role("button", name="system", exact=True).first.click()
            page.wait_for_timeout(1200)
            page.get_by_placeholder("RESET").scroll_into_view_if_needed()
            page.wait_for_timeout(400)
            page.screenshot(path=str(OUT / "30-settings-factory-reset.png"), full_page=True)
            results["panel_visible"] = page.get_by_placeholder("RESET").count() > 0
            results["button_disabled_before_typing"] = page.get_by_role(
                "button", name="Reset everything").is_disabled()

            page.get_by_placeholder("RESET").fill("RESET")
            page.wait_for_timeout(200)
            results["button_enabled_after_typing"] = not page.get_by_role(
                "button", name="Reset everything").is_disabled()
            page.get_by_role("button", name="Reset everything").click()
            page.wait_for_timeout(4000)
            page.screenshot(path=str(OUT / "31-after-factory-reset.png"), full_page=True)
            results["console_errors"] = [e for e in errors if "ResizeObserver" not in e][:3]
            browser.close()

        after = httpx.get(f"http://127.0.0.1:{port}/api/system/factory-reset", timeout=30).json()
        results["after"] = {"counts": after["counts"], "workspace_files": after["workspace_files"],
                            "data_files": after["data_files"]}
        health = httpx.get(f"http://127.0.0.1:{port}/api/system/health", timeout=30)
        results["health_after"] = health.status_code
        convs = httpx.get(f"http://127.0.0.1:{port}/api/conversations", timeout=30).json()
        results["conversations_after"] = len(convs.get("conversations", convs) if isinstance(convs, dict) else convs)
        # the app must still be able to save a new conversation
        created = httpx.post(f"http://127.0.0.1:{port}/api/conversations",
                            json={"title": "post-reset"}, timeout=30)
        results["can_create_conversation_after_reset"] = created.status_code < 400

        checks = {
            "preview_had_seed": results["preview"]["counts"].get("messages") == 1,
            "preview_had_files": results["preview"]["workspace_files"] == 3,
            "panel_visible": results["panel_visible"],
            "button_guard": results["button_disabled_before_typing"] and results["button_enabled_after_typing"],
            "messages_cleared": (after["counts"].get("messages") or 0) == 0,
            "providers_cleared": (after["counts"].get("providers") or 0) == 0,
            "memories_cleared": (after["counts"].get("memories") or 0) == 0,
            "workspace_empty": after["workspace_files"] == 0,
            "no_console_errors": not results["console_errors"],
            "app_healthy": results["health_after"] == 200,
            "app_usable": results["can_create_conversation_after_reset"],
        }
        results["checks"] = checks
        results["ok"] = all(checks.values())
    finally:
        api.terminate()
        try:
            api.wait(timeout=10)
        except Exception:
            api.kill()
        log.close()

    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0 if results.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
