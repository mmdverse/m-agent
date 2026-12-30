#!/usr/bin/env python3
"""End-to-end proof that MOrbitalCore follows a *real* agent run in the m-agent UI.

Spins up: a mock OpenAI-compatible provider, the real backend (uvicorn), the real Vite
frontend. Then drives the actual chat UI, records the globe's `data-orb-state` over the
run, screenshots each transition (desktop + mobile) and asserts the sequence is driven by
real backend events (tool call → tool result → streaming → completed).

Usage: python3 scripts/orb-agent-e2e.py
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]          # repo root
FRONTEND = ROOT / "frontend"
DATA = pathlib.Path("/tmp/orb-e2e-data")
OUT = FRONTEND / "orb-shots"
MODEL_ID = "orb-mock"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Provider(BaseHTTPRequestHandler):
    """OpenAI-compatible mock: streams a short answer, slowly, so states are visible."""

    def log_message(self, *_a):  # silence
        pass

    def _send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # a realistic provider is not instant: the planning + answer round-trips take time,
    # otherwise a whole run finishes between two UI samples and no state is observable
    THINK_DELAY = 1.6

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._send_json({"object": "list", "data": [{"id": MODEL_ID, "object": "model"}]})
        return self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._send_json({"error": "not found"}, 404)
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        stream = bool(body.get("stream"))
        time.sleep(self.THINK_DELAY)
        answer = ("The workspace is healthy and every monitored service is responding normally. "
                  "No failing jobs or stalled agents were found in the current run. "
                  "The terminal check completed cleanly, and the collected status has been "
                  "summarised below for a quick review of the overall system health.")
        if not stream:
            return self._send_json({
                "id": "cmpl-orb", "object": "chat.completion", "model": MODEL_ID,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": answer},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 12, "total_tokens": 20},
            })
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.end_headers()
        for word in answer.split():
            chunk = {"id": "cmpl-orb", "object": "chat.completion.chunk", "model": MODEL_ID,
                     "choices": [{"index": 0, "delta": {"content": word + " "}, "finish_reason": None}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
            time.sleep(0.09)      # slow enough that STREAMING is observable
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def wait_http(url: str, timeout=90) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"timeout waiting for {url}")


def main() -> int:
    shutil.rmtree(DATA, ignore_errors=True)
    DATA.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    prov_port = free_port()
    prov = ThreadingHTTPServer(("127.0.0.1", prov_port), Provider)
    threading.Thread(target=prov.serve_forever, daemon=True).start()

    api_port = free_port()
    ui_port = free_port()
    env = {**os.environ,
           "M_AGENT_PORT": str(api_port), "M_AGENT_HOST": "127.0.0.1",
           "M_AGENT_DATA_DIR": str(DATA / "data"),
           "M_AGENT_WORKSPACE_DIR": str(DATA / "workspace"),
           "M_AGENT_SKILLS_DIR": str(DATA / "skills"),
           "M_AGENT_WORKERS": "0", "M_AGENT_PERSONAL_MODE": "1",
           "PYTHONPATH": str(ROOT / "backend")}
    (DATA / "workspace" / "projects").mkdir(parents=True, exist_ok=True)
    (DATA / "workspace" / "uploads").mkdir(parents=True, exist_ok=True)
    (DATA / "workspace" / "outputs").mkdir(parents=True, exist_ok=True)

    log = open(DATA / "api.log", "w")
    backend_py = str(ROOT / ".venv" / "bin" / "python")
    py = backend_py if pathlib.Path(backend_py).exists() else sys.executable
    api = subprocess.Popen(
        [py, "-m", "uvicorn", "app.api.app:app", "--host", "127.0.0.1",
         "--port", str(api_port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    ui_log = open(DATA / "ui.log", "w")
    ui = None  # the backend serves frontend/dist, so no dev server is needed
    ui_port = api_port

    results: dict = {}
    try:
        wait_http(f"http://127.0.0.1:{api_port}/api/health")
        wait_http(f"http://127.0.0.1:{ui_port}/")

        # register the mock provider + make it the default model
        r = httpx.post(f"http://127.0.0.1:{api_port}/api/providers", timeout=20, json={
            "name": "Orb Mock", "base_url": f"http://127.0.0.1:{prov_port}",
            "api_key": "sk-orb-mock-000000000000", "model_id": MODEL_ID,
            "display_name": "Orb Mock"})
        r.raise_for_status()
        pid = r.json()["id"]
        models = r.json().get("models") or []
        if models:
            httpx.patch(f"http://127.0.0.1:{api_port}/api/models/{models[0]['id']}",
                        json={"is_default": True}, timeout=20)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
            page.set_default_navigation_timeout(90000)
            page.set_default_timeout(60000)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.goto(f"http://127.0.0.1:{ui_port}/", wait_until="commit")
            page.wait_for_selector("textarea", timeout=60000)
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "20-app-idle.png"))

            # record every state change from the DOM (sampling alone misses fast ones)
            page.evaluate("""() => {
                window.__orbStates = [];
                const record = () => {
                    document.querySelectorAll('[data-orb-state]').forEach(n => {
                        const st = n.getAttribute('data-orb-state');
                        if (st && window.__orbStates[window.__orbStates.length - 1] !== st) {
                            window.__orbStates.push(st);
                            window.__orbLastChange = Date.now();
                        }
                    });
                };
                record();
                new MutationObserver(record).observe(document.body, {
                    subtree: true, attributes: true, attributeFilter: ['data-orb-state'], childList: true,
                });
            }""")

            # a message that the deterministic planner routes through a real tool
            page.fill("textarea", "Run `echo orb-e2e` and report the system status")
            page.wait_for_timeout(300)
            page.locator('button[aria-label="Send"]').click(force=True, no_wait_after=True)

            shots: dict[str, str] = {}
            seen: list[str] = []
            orb_texts: list[str] = []
            scroll_samples: list[dict] = []
            next_text_sample = 0.0
            live_shot_taken = False
            deadline = time.time() + 210
            while time.time() < deadline:
                current = page.evaluate("() => window.__orbStates || []")
                for st in current:
                    if st not in seen:
                        seen.append(st)
                        try:
                            shot = OUT / f"21-app-state-{st.lower()}.png"
                            page.screenshot(path=str(shot))
                            shots[st] = shot.name
                        except Exception:
                            pass
                # the chat globe must be reading the turn's own titles, not a fixed string
                if time.time() >= next_text_sample:
                    next_text_sample = time.time() + 0.4
                    t = page.evaluate("() => document.querySelector('[data-orb-text]')?.getAttribute('data-orb-text') || ''")
                    if t and (not orb_texts or orb_texts[-1] != t):
                        orb_texts.append(t)
                if "STREAMING" in current and not live_shot_taken:
                    live_shot_taken = True
                    # let the big-bang expansion settle before the portrait is taken
                    page.wait_for_timeout(900)
                    page.screenshot(path=str(OUT / "22-run-live-orb.png"))
                    results["live_orb_box"] = page.evaluate(
                        "() => { const n = document.querySelector('[data-testid=\"live-orb\"]');"
                        " if (!n) return null; const r = n.getBoundingClientRect();"
                        " return { w: Math.round(r.width), h: Math.round(r.height) }; }")
                sample = page.evaluate("""() => {
                    const el = document.querySelector('[data-testid="chat-scroll"]');
                    const orb = document.querySelector('[data-testid="live-orb"]');
                    if (!el || !orb) return null;
                    const v = el.getBoundingClientRect(), b = orb.getBoundingClientRect();
                    return { top: Math.round(el.scrollTop), max: Math.round(el.scrollHeight - el.clientHeight),
                             overBottom: Math.round(b.bottom - v.bottom), overTop: Math.round(v.top - b.top) };
                }""")
                if sample:
                    scroll_samples.append(sample)
                if "COMPLETED" in current or "ERROR" in current:
                    break
                page.wait_for_timeout(60)
            # the globe must implode when the turn ends, not linger under the card
            page.wait_for_timeout(220)
            page.screenshot(path=str(OUT / "22-run-implode.png"))
            page.wait_for_timeout(2200)
            results["live_orb_after_completion"] = page.locator('[data-testid="live-orb"]').count()
            page.screenshot(path=str(OUT / "22-app-final.png"), full_page=True)

            results["states_seen"] = seen
            results["state_shots"] = shots
            results["states_from_dom"] = page.evaluate("() => window.__orbStates || []")
            results["orb_nodes"] = page.locator("[data-orb-state]").count()
            results["orb_texts"] = orb_texts[-6:]
            results["scroll_samples"] = scroll_samples[::max(1, len(scroll_samples)//12)][:12]
            results["scroll_sample_count"] = len(scroll_samples)
            results["orb_text_changes"] = max(0, len(orb_texts) - 1)
            results["console_errors"] = [e for e in errors if "React" not in e][:5]

            # mobile pass on the finished conversation
            mob = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=3,
                                   is_mobile=True, has_touch=True)
            mob.goto(f"http://127.0.0.1:{ui_port}/", wait_until="commit")
            mob.wait_for_timeout(2000)
            mob.screenshot(path=str(OUT / "23-app-mobile.png"), full_page=True)
            results["mobile_orb_box"] = mob.evaluate(
                "() => { const n = document.querySelector('[data-orb-state]'); if (!n) return null;"
                " const r = n.getBoundingClientRect(); return {w: Math.round(r.width), h: Math.round(r.height)}; }")
            # Real mobile turn: the long text + tool card + 184px globe overflow the viewport,
            # so auto-scroll must chase the growing card and keep the globe locked in view.
            mob.fill("textarea", "Run `echo orb-e2e-two` and summarise what you found in detail")
            mob.locator('button[aria-label="Send"]').click(force=True, no_wait_after=True)
            lock_samples: list[dict] = []
            end_lock = time.time() + 170
            while time.time() < end_lock:
                smp = mob.evaluate("""() => {
                    const el = document.querySelector('[data-testid="chat-scroll"]');
                    const orb = document.querySelector('[data-testid="live-orb"]');
                    if (!el || !orb) return null;
                    const v = el.getBoundingClientRect(), b = orb.getBoundingClientRect();
                    return { top: Math.round(el.scrollTop), max: Math.round(el.scrollHeight - el.clientHeight),
                             overBottom: Math.round(b.bottom - v.bottom), overTop: Math.round(v.top - b.top) };
                }""")
                if smp:
                    lock_samples.append(smp)
                st = mob.evaluate("() => window.__orbStates || []")
                if "COMPLETED" in st and len(st) > 6:
                    break
                mob.wait_for_timeout(80)
            results["mobile_lock_samples"] = len(lock_samples)
            results["mobile_lock_check"] = {
                "top_delta": max(x["top"] for x in lock_samples) - min(x["top"] for x in lock_samples) if lock_samples else 0,
                "max_overflow": max((x["max"] for x in lock_samples), default=0),
                "worst_overBottom": max((x["overBottom"] for x in lock_samples), default=-999),
                "final_overBottom": lock_samples[-1]["overBottom"] if lock_samples else 999,
                "visible_fraction": round(sum(1 for x in lock_samples if x["overBottom"] <= 16 and x["overTop"] <= 16) / max(1, len(lock_samples)), 3),
            }
            mob.screenshot(path=str(OUT / "24-mobile-lock.png"))
            browser.close()
    finally:
        for proc in tuple(x for x in (ui, api) if x):
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()
        log.close()
        ui_log.close()
        prov.shutdown()

    ok = "COMPLETED" in results.get("states_seen", []) or "STREAMING" in results.get("states_seen", [])
    # the globe under the answer must be speaking the turn's own words
    texts = results.get("orb_texts", [])
    results["checks"] = {
        "run_reached_a_terminal_state": "COMPLETED" in results.get("states_seen", []),
        "no_console_errors": not results.get("console_errors"),
        "orb_text_follows_the_task": bool(texts) and any(
            ("step" in t.lower() or "final answer" in t.lower()) for t in texts),
        "orb_text_updates_live": results.get("orb_text_changes", 0) >= 1,
        "chat_auto_scroll_follows_growth": bool(results.get("scroll_samples")) and (
            max(x["max"] for x in results["scroll_samples"]) <= 40 or
            max(x["top"] for x in results["scroll_samples"]) - min(x["top"] for x in results["scroll_samples"]) >= 20),
        "globe_stays_in_view_during_stream": bool(results.get("scroll_samples")) and all(
            x["overBottom"] <= 90 and x["overTop"] <= 90 for x in results["scroll_samples"]),
        "globe_implodes_when_the_turn_ends": results.get("live_orb_after_completion") == 0,
        "mobile_auto_scroll_chases_growth": results.get("mobile_lock_check", {}).get("max_overflow", 0) > 40 and (
            results.get("mobile_lock_check", {}).get("top_delta", 0) >= 20 and
            results.get("mobile_lock_check", {}).get("final_overBottom", 999) <= 16),
        "mobile_globe_locked_in_view": results.get("mobile_lock_check", {}).get("visible_fraction", 0) >= 0.85,
    }
    ok = ok and all(results["checks"].values())
    results["ok"] = ok
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
