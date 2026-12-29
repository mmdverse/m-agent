#!/usr/bin/env python3
"""Drive the MOrbitalCore visual lab with Playwright: screenshots + motion/interaction checks.

Usage: python3 scripts/orb-lab-shots.py [--base http://127.0.0.1:5177] [--out orb-shots]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

from playwright.sync_api import sync_playwright


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5177")
    ap.add_argument("--out", default="orb-shots")
    args = ap.parse_args()

    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, object] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])

        # ---------- desktop: both layouts ----------
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        logs: list[str] = []
        page.on("console", lambda m: logs.append(f"{m.type}: {m.text}"))
        page.on("pageerror", lambda e: logs.append(f"pageerror: {e}"))
        page.goto(f"{args.base}/orb-preview.html", wait_until="domcontentloaded")
        page.wait_for_selector('[data-orb-ready="1"]', timeout=20000)
        page.wait_for_timeout(1400)
        page.screenshot(path=str(out / "01-bands-and-scatter.png"), full_page=True)
        page.locator('[data-testid="stage-bands"]').screenshot(path=str(out / "02-bands.png"))
        page.locator('[data-testid="stage-scatter"]').screenshot(path=str(out / "03-scatter.png"))

        # ---------- motion: the globe must actually rotate ----------
        frame_a = page.locator('[data-testid="stage-bands"]').screenshot()
        page.wait_for_timeout(700)
        frame_b = page.locator('[data-testid="stage-bands"]').screenshot()
        results["rotates"] = frame_a != frame_b

        # ---------- pulses at three latitudes ----------
        for name, idx in (("north", 0), ("equator", 1), ("south", 2)):
            page.locator('[data-testid="stage-bands"]').scroll_into_view_if_needed()
            page.get_by_role("button", name=f"pulse {name}").first.click()
            page.wait_for_timeout(420)
            page.locator('[data-testid="stage-bands"]').screenshot(path=str(out / f"04-pulse-{name}.png"))
        page.get_by_role("button", name="burst ×3").first.click()
        page.wait_for_timeout(360)
        page.locator('[data-testid="stage-bands"]').screenshot(path=str(out / "05-pulse-burst.png"))

        # ---------- drag with the mouse ----------
        box = page.locator('[data-testid="stage-bands"] canvas').bounding_box()
        assert box, "canvas not found"
        before = page.locator('[data-testid="stage-bands"]').screenshot()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(cx, cy)
        page.mouse.down()
        for dx in range(0, 160, 16):
            page.mouse.move(cx + dx, cy + dx * 0.15)
            page.wait_for_timeout(16)
        page.mouse.up()
        page.wait_for_timeout(120)
        after = page.locator('[data-testid="stage-bands"]').screenshot(path=str(out / "06-after-drag.png"))
        results["drag_changes_frame"] = before != after

        # ---------- agent states ----------
        for state in ("THINKING", "TOOL_CALL", "STREAMING", "ERROR"):
            page.get_by_role("button", name=state, exact=True).first.click()
            page.wait_for_timeout(700)
            page.locator('[data-testid="stage-bands"]').screenshot(path=str(out / f"07-state-{state.lower()}.png"))
        page.get_by_role("button", name="IDLE", exact=True).first.click()

        # ---------- fps + pulse counter ----------
        fps = page.evaluate(
            """() => new Promise(res => {
                let n = 0; const t0 = performance.now();
                const tick = () => { n++; if (performance.now() - t0 < 2000) requestAnimationFrame(tick);
                                     else res(Math.round(n / ((performance.now() - t0) / 1000))); };
                requestAnimationFrame(tick);
            })"""
        )
        results["fps_desktop"] = fps
        results["pulse_count"] = page.evaluate("() => window.__orb.bands.pulseCount()")
        results["stats"] = page.evaluate("() => window.__orb.bands.stats ? window.__orb.bands.stats() : null")
        results["snapshot_png"] = bool(page.evaluate("() => (window.__orb.bands.snapshot() || '').startsWith('data:image/png')"))

        # ---------- mobile ----------
        mobile = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        mobile.goto(f"{args.base}/orb-preview.html", wait_until="domcontentloaded")
        mobile.wait_for_timeout(1200)
        mobile.screenshot(path=str(out / "08-mobile.png"), full_page=True)
        mbox = mobile.locator('[data-testid="stage-bands"]').bounding_box()
        if mbox:
            # touch drag
            m = mobile.locator('[data-testid="stage-bands"] canvas')
            before_m = m.screenshot()
            mx, my = mbox["x"] + mbox["width"] / 2, mbox["y"] + mbox["height"] / 2
            mobile.touchscreen.tap(mx, my)
            mobile.wait_for_timeout(300)
            mobile.mouse.move(mx, my)
            mobile.mouse.down()
            for dx in range(0, 90, 15):
                mobile.mouse.move(mx + dx, my)
                mobile.wait_for_timeout(16)
            mobile.mouse.up()
            mobile.wait_for_timeout(120)
            mobile.locator('[data-testid="stage-bands"] canvas').screenshot(path=str(out / "09-mobile-after-touch-drag.png"))
            results["mobile_touch_changes_frame"] = before_m != m.screenshot()
        results["fps_mobile"] = mobile.evaluate(
            """() => new Promise(res => {
                let n = 0; const t0 = performance.now();
                const tick = () => { n++; if (performance.now() - t0 < 1500) requestAnimationFrame(tick);
                                     else res(Math.round(n / ((performance.now() - t0) / 1000))); };
                requestAnimationFrame(tick);
            })"""
        )
        mobile.close()

        # ---------- reduced motion ----------
        rm = browser.new_context(viewport={"width": 900, "height": 700}, reduced_motion="reduce")
        rpage = rm.new_page()
        rpage.goto(f"{args.base}/orb-preview.html", wait_until="domcontentloaded")
        rpage.wait_for_selector('[data-orb-ready="1"]')
        rpage.wait_for_timeout(1800)
        a = rpage.locator('[data-testid="stage-bands"]').screenshot()
        rpage.wait_for_timeout(600)
        b = rpage.locator('[data-testid="stage-bands"]').screenshot(path=str(out / "10-reduced-motion.png"))
        results["reduced_motion_is_static"] = a == b
        rm.close()

        results["console_errors"] = [l for l in logs if l.startswith(("error", "pageerror"))]
        browser.close()

    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
