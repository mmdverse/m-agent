#!/usr/bin/env python3
"""The mobile keyboard must fold away when a message is sent.

Boots the real backend + built UI, opens the chat on a phone-sized touch viewport, focuses the
composer, types a message and taps Send. Then asserts that the composer no longer holds focus
— which is what makes the on-screen keyboard close.

Usage: python3 scripts/mobile-keyboard-e2e.py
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

ROOT = pathlib.Path(__file__).resolve().parents[2]        # repo root
DATA = pathlib.Path("/tmp/mkb-e2e-data")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> int:
    shutil.rmtree(DATA, ignore_errors=True)
    for d in ("data/logs", "data/cache", "data/database", "workspace/projects",
              "workspace/uploads", "workspace/outputs", "skills"):
        (DATA / d).mkdir(parents=True, exist_ok=True)

    port = free_port()
    env = {
        **os.environ,
        "M_AGENT_PORT": str(port), "M_AGENT_HOST": "127.0.0.1",
        "M_AGENT_DATA_DIR": str(DATA / "data"),
        "M_AGENT_WORKSPACE_DIR": str(DATA / "workspace"),
        "M_AGENT_SKILLS_DIR": str(DATA / "skills"),
        "M_AGENT_WORKERS": "0", "M_AGENT_PERSONAL_MODE": "1",
        "PYTHONPATH": str(ROOT / "backend"),
    }
    log = open(DATA / "api.log", "w")
    api = subprocess.Popen(
        [str(ROOT / ".venv/bin/python"), "-m", "uvicorn", "app.api.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
    )

    results: dict = {}
    try:
        for _ in range(240):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/api/system/health", timeout=2).status_code < 500:
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 844},
                                    device_scale_factor=3, is_mobile=True, has_touch=True)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(60000)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="commit")
            page.wait_for_selector("textarea", timeout=60000)
            page.wait_for_timeout(900)

            box = page.locator("textarea").first
            box.click()
            page.wait_for_timeout(150)
            results["focused_before"] = page.evaluate(
                "() => document.activeElement && document.activeElement.tagName")

            box.type("keyboard check", delay=12)
            page.wait_for_timeout(120)

            page.locator('button[aria-label="Send"]').click(force=True, no_wait_after=True)
            page.wait_for_timeout(450)

            results["active_after"] = page.evaluate("""() => {
                const el = document.activeElement;
                return { tag: el ? el.tagName : null, is_composer: el ? el.tagName === 'TEXTAREA' : false };
            }""")
            results["composer_value_after"] = page.evaluate(
                "() => (document.querySelector('textarea') || {}).value || ''")
            results["console_errors"] = errors[:5]
            browser.close()
    finally:
        api.terminate()
        try:
            api.wait(timeout=10)
        except Exception:  # noqa: BLE001
            api.kill()
        log.close()

    checks = {
        "composer_was_focused": results.get("focused_before") == "TEXTAREA",
        "keyboard_closed_after_send": not (results.get("active_after") or {}).get("is_composer"),
        "composer_cleared": results.get("composer_value_after") == "",
        "no_console_errors": not results.get("console_errors"),
    }
    results["checks"] = checks
    results["ok"] = all(checks.values())
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0 if results["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
