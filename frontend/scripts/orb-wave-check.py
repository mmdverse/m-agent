#!/usr/bin/env python3
"""Prove the click wave on the live canvas — wiring, vertical direction, decay.

What is checked here is the part that only a browser can tell us: that a real pointer click
lands on the right row of the globe and starts a wave there. The wave itself is vertical
(it sweeps the rows from the impact latitude towards both poles, lifting them), so the
profile is watched per *latitude* over time, not per longitude:

  · clicking the middle fires at the front of the sphere;
  · clicking lower and lower walks the impact southwards (finning in the south);
  · the wave is alive after the click and travels DOWN over the rows over time;
  · the wave lights whole rows (every longitude of a row moves together);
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


def profile(page) -> list[dict]:
    raw = page.evaluate("() => window.__orb.bands.pulseProfile(11)")
    if not raw:
        return []
    return raw


def rows_energy(raw: list[dict]) -> dict[float, float]:
    """Mean energy per latitude bucket (the wave is a row band: longitude is irrelevant)."""
    rows: dict[float, list[float]] = {}
    for r in raw:
        rows.setdefault(round(r["lat"], 2), []).append(r["energy"])
    return {k: sum(v) / len(v) for k, v in sorted(rows.items())}


def crest_width_rows(raw: list[dict]) -> int:
    """How many sampled rows carry real energy (>0.5) at once — the sequential wave
    lifts one row (at most two adjacent) instead of a wide band all together."""
    rows: dict[float, list[float]] = {}
    for r in raw:
        rows.setdefault(round(r["lat"], 2), []).append(r["energy"])
    return sum(1 for v in rows.values() if max(v) > 0.5)


def lit_row_spread(raw: list[dict]) -> float:
    """Max energy spread *inside* any lit row — ~0 when the whole row moves together."""
    rows: dict[float, list[float]] = {}
    for r in raw:
        rows.setdefault(round(r["lat"], 2), []).append(r["energy"])
    lit = [v for v in rows.values() if max(v) > 0.05]
    if not lit:
        return 0.0
    return max(max(v) - min(v) for v in lit)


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

        # one clean click in the middle, then watch the wave travel down the rows
        page.mouse.click(cx, box["y"] + box["height"] * 0.5)
        out["centre_origin"] = page.evaluate("() => window.__orb.bands.lastPulse()")
        early_raw = profile(page)
        early_rows = rows_energy(early_raw)
        page.wait_for_timeout(420)
        late_raw = profile(page)
        late_rows = rows_energy(late_raw)
        page.wait_for_timeout(2600)
        rest_raw = profile(page)
        rest_rows = rows_energy(rest_raw)
        out["wave"] = {
            "early": early_rows, "late": late_rows, "rest": rest_rows,
            "lit_row_spread": round(lit_row_spread(late_raw), 3),
            "crest_rows_early": crest_width_rows(early_raw),
            "crest_rows_late": crest_width_rows(late_raw),
        }
        page.screenshot(path=str(OUT / "40-wave-still.png"), clip=box)
        browser.close()

    land = out["landings"]
    lat = [land["top"]["latitude"], land["middle"]["latitude"], land["bottom"]["latitude"]]
    peak_early = max(early_rows, key=lambda k: early_rows[k])
    peak_late = max(late_rows, key=lambda k: late_rows[k])
    # origin row: nearest sampled bucket to where the click actually landed
    origin = min(early_rows, key=lambda k: abs(k - round(land["middle"]["latitude"] * 2) / 2))
    checks = {
        "click_middle_hits_the_front": abs(land["middle"]["longitude"]) < 0.6,
        "click_walks_southwards": lat[0] > lat[1] > lat[2],
        "click_bottom_is_the_south": lat[2] < -0.15,
        "wave_fires": max(early_rows.values()) > 0.15,
        "row_band_whole_rows_react": out["wave"]["lit_row_spread"] < 0.08,
        "wave_leaves_the_origin_row": late_rows[origin] < early_rows[origin] - 0.15
            and peak_early != peak_late and max(late_rows.values()) > 0.1,
        "crest_lifts_one_row_at_a_time": out["wave"]["crest_rows_early"] <= 2
            and out["wave"]["crest_rows_late"] <= 2,
        "wave_decays_to_rest": max(rest_rows.values()) < 0.05,
    }
    out["checks"] = checks
    out["ok"] = all(v for k, v in checks.items() if isinstance(v, bool))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
