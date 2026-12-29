#!/usr/bin/env python3
"""Prove the click wave on the live canvas — wiring, direction, spread, decay.

What is checked here is the part that only a browser can tell us: that a real pointer click
lands on the right point of the globe and starts a wave there. The shape of the wave itself
(front radius, both-side symmetry, decay curve) is unit-tested deterministically in
`src/orb/pulses.test.ts`.

  · clicking the middle fires at the front of the sphere;
  · clicking lower and lower walks the impact southwards (finishing in the south);
  · the wave is alive after the click and expands laterally over time;
  · it decays back to rest.

Usage: python3 scripts/orb-wave-check.py [--base http://127.0.0.1:5177]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

OUT = pathlib.Path(__file__).resolve().parents[1] / "orb-shots"


def profile(page) -> dict:
    raw = page.evaluate("() => window.__orb.bands.pulseProfile(19)")
    if not raw:
        return {"total": 0, "width": 0}
    lit = [r for r in raw if abs(r["twist"]) > 0.02]
    total = sum(abs(r["twist"]) for r in raw)
    best = max(raw, key=lambda r: abs(r["twist"]))
    return {
        "total": round(total, 3),
        "width": round((max(r["x"] for r in lit) - min(r["x"] for r in lit)) if lit else 0, 3),
        "peak_x": round(best["x"], 2),
        "peak_y": round(best["y"], 2),
        "peak_twist": round(best["twist"], 3),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5177")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    out: dict = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1100, "height": 900}, device_scale_factor=1)
        page.goto(f"{args.base}/orb-preview.html", wait_until="domcontentloaded")
        page.wait_for_selector('[data-orb-ready="1"]')
        page.wait_for_timeout(1500)
        box = page.locator('[data-testid="stage-bands"]').bounding_box()
        cx = box["x"] + box["width"] / 2

        # where does a click land? walk from the top edge to the bottom edge
        landings = {}
        for name, frac in (("top", 0.14), ("middle", 0.5), ("bottom", 0.86)):
            page.mouse.click(cx, box["y"] + box["height"] * frac)
            landings[name] = page.evaluate("() => window.__orb.bands.lastPulse()")
            page.wait_for_timeout(2200)  # let it die before the next click
        out["landings"] = landings

        # one clean click in the middle, then watch the wave grow and die
        page.mouse.click(cx, box["y"] + box["height"] * 0.5)
        out["centre_origin"] = page.evaluate("() => window.__orb.bands.lastPulse()")
        early = profile(page)
        page.wait_for_timeout(320)
        late = profile(page)
        page.wait_for_timeout(2600)
        rest = profile(page)
        out["wave"] = {"early": early, "late": late, "rest": rest}
        page.screenshot(path=str(OUT / "40-wave-still.png"), clip=box)
        browser.close()

    land = out["landings"]
    lat = [land["top"]["latitude"], land["middle"]["latitude"], land["bottom"]["latitude"]]
    checks = {
        "click_middle_hits_the_front": abs(land["middle"]["longitude"]) < 0.6,
        "click_walks_southwards": lat[0] > lat[1] > lat[2],
        "click_bottom_is_the_south": lat[2] < -0.15,
        "wave_fires": max(early["total"], late["total"]) > 0.5,
        "wave_spreads_laterally": late["width"] > early["width"] + 0.05,
        "wave_decays_to_rest": rest["total"] < 0.2,
    }
    out["checks"] = checks
    out["ok"] = all(checks.values())
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
