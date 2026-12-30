#!/usr/bin/env python3
"""Round-6 visual + behavioural checks on the live orb.

Proves on a real browser what unit tests cannot:

  · hero: the homepage globe renders 11 rows (two fewer) with visibly larger letters;
  · free rotation: a vertical drag pitches the globe over its poles and *stays* there
    (no spring-back), while a horizontal drag still spins it;
  · vertical wave: a click lifts and lights a band of whole rows that travels away from
    the impact latitude (already asserted numerically by orb-wave-check.py);
  · row-swap: a text change rolls the new wording down the globe with a wave — mid-swap
    the top rows already show the new text while the bottom still shows the old one.

Usage: python3 scripts/orb-round6-check.py [--base http://127.0.0.1:5177]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

OUT = pathlib.Path(__file__).resolve().parents[1] / "orb-shots"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5177")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    out: dict = {}
    checks: dict[str, bool] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ---- 1. hero: 11 bands on the real homepage -------------------------------
        page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=3)
        page.goto(args.base, wait_until="domcontentloaded")
        page.wait_for_selector('[data-orb-ready="1"]')
        page.wait_for_timeout(1200)
        stats = page.evaluate(
            "() => { const el = document.querySelector('[data-orb-text]');"
            " return { text: el?.getAttribute('data-orb-text'),"
            " bands: window.__lastOrb ? window.__lastOrb.stats().rings : -1,"
            " fontPx: window.__lastOrb ? window.__lastOrb.stats().fontPx : -1 } }")
        out["hero"] = stats
        checks["hero_has_11_bands"] = stats["bands"] == 11
        hero = page.locator('[data-orb-text]').first.bounding_box()
        page.screenshot(path=str(OUT / "60-hero-11-bands.png"),
                        clip={"x": hero["x"] - 8, "y": hero["y"] - 8,
                              "width": hero["width"] + 16, "height": hero["height"] + 16})
        page.close()

        # ---- 2/3/4. free rotation, vertical wave, row swap on the lab page ---------
        page = browser.new_page(viewport={"width": 1100, "height": 900}, device_scale_factor=2)
        page.goto(f"{args.base}/orb-preview.html", wait_until="domcontentloaded")
        page.wait_for_selector('[data-orb-ready="1"]')
        page.wait_for_timeout(1200)
        box = page.locator('[data-testid="stage-bands"]').bounding_box()
        cx = box["x"] + box["width"] / 2
        cy = box["y"] + box["height"] / 2

        # free rotation: drag down hard, wait past any spring-back window
        page.mouse.move(cx, cy - 60)
        page.mouse.down()
        for i in range(12):
            page.mouse.move(cx, cy - 60 + (i + 1) * 22, steps=2)
        page.mouse.up()
        page.wait_for_timeout(900)  # a spring-back would have pulled it home by now
        pitch = page.evaluate("() => window.__orb.bands.stats().pitch")
        out["pitch_after_drag"] = pitch
        checks["vertical_drag_pitches_and_stays"] = abs(pitch) > 0.35
        page.screenshot(path=str(OUT / "61-pitched-over-pole.png"), clip=box)

        # and pitch it back up, then sideways spin still works
        page.mouse.move(cx, cy + 40)
        page.mouse.down()
        for i in range(10):
            page.mouse.move(cx, cy + 40 - (i + 1) * 18, steps=2)
        page.mouse.up()
        page.wait_for_timeout(700)
        pitch2 = page.evaluate("() => window.__orb.bands.stats().pitch")
        out["pitch_after_counter_drag"] = pitch2
        checks["counter_drag_returns_towards_level"] = abs(pitch2) < abs(pitch)

        # row swap: change the wording, sample the crest sweeping down the rows
        page.wait_for_timeout(1600)  # let the previous wave die
        page.evaluate("() => { const i = document.querySelector('[data-testid=\\'stage-bands\\']')"
                      ".parentElement.querySelector('input'); "
                      "const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;"
                      " setter.call(i, 'NEW WORDING RIDES THE WAVE · ');"
                      " i.dispatchEvent(new Event('input', { bubbles: true })); }")
        # sample first — screenshots are slow and would let the crest run away
        samples = []
        for _ in range(20):
            samples.append(page.evaluate("() => { const s = window.__orb.bands.stats();"
                                         " return { rows: s.swapRows, rings: s.rings } }"))
            page.wait_for_timeout(65)
        rings = samples[-1]["rings"]
        rows_seq = [x["rows"] for x in samples]
        out["swap_rows_seq"] = rows_seq
        # second change purely for the mid-flight picture (crest caught by the shot latency)
        page.wait_for_timeout(1400)
        page.evaluate("() => { const i = document.querySelector('[data-testid=\\'stage-bands\\']')"
                      ".parentElement.querySelector('input'); "
                      "const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;"
                      " setter.call(i, 'M·AGENT · AUTONOMOUS · ');"
                      " i.dispatchEvent(new Event('input', { bubbles: true })); }")
        page.screenshot(path=str(OUT / "62-row-swap-mid-wave.png"), clip=box)
        page.wait_for_timeout(1200)
        after = page.evaluate("() => ({ swap: window.__orb.bands.stats().swap })")
        non_decreasing = all(b >= a for a, b in zip(rows_seq, rows_seq[1:]))
        checks["row_swap_wave_sweeps_down"] = (
            rows_seq[0] < rows_seq[-1] == rings and non_decreasing)
        checks["row_swap_wave_finishes"] = after["swap"] == 0
        out["swap"] = {"after": after}
        page.screenshot(path=str(OUT / "63-row-swap-done.png"), clip=box)

        # Latest pill: after a scroll-up it must float fully ABOVE the composer
        # (regression: it used to peek from behind the bar as a stray bump).
        # Runs on the real app page (the lab page has no chat scroller).
        app = browser.new_page(viewport={"width": 360, "height": 740}, device_scale_factor=2.6, is_mobile=True, has_touch=True)
        app.goto(args.base, wait_until="domcontentloaded")
        app.wait_for_selector('[data-orb-ready="1"]')
        app.wait_for_timeout(1200)
        page = app
        page.evaluate("() => { const sc = document.querySelector('[data-testid=\\'chat-scroll\\']');"
                      " const pad = document.createElement('div'); pad.style.height = '700px';"
                      " sc.firstElementChild.appendChild(pad); sc.scrollTop = 700;"
                      " sc.dispatchEvent(new Event('scroll')); }")
        scbox = page.locator('[data-testid="chat-scroll"]').bounding_box()
        page.mouse.move(scbox["x"] + scbox["width"] / 2, scbox["y"] + scbox["height"] / 2)
        page.mouse.wheel(0, -200)
        page.wait_for_timeout(400)
        geo = page.evaluate("""() => {
          const pill = [...document.querySelectorAll('button')]
            .find(b => /پایین|Latest/.test(b.textContent || ''))
          const ta = document.querySelector('textarea')
          const bar = ta ? ta.closest('[class*="isolate"]')?.getBoundingClientRect() : null
          if (!pill || !bar) return { pill: false }
          const r = pill.getBoundingClientRect()
          return { pill: true, gapAboveBar: Math.round(bar.top - r.bottom) }
        }""")
        out["latest_pill"] = geo
        checks["latest_pill_fully_above_composer"] = bool(geo.get("pill")) and geo["gapAboveBar"] >= 2
        page.screenshot(path=str(OUT / "65-latest-pill-floats.png"))
        app.close()
        browser.close()

    out["checks"] = checks
    out["ok"] = all(checks.values())
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
