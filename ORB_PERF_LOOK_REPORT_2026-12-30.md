# Glob lag + look rebuild + Spuntino removal — 2026-12-30

Round: «Orb یه لگ خیلی شدید پیش اورده. خیلیم زشت شده. اون فونت جدید هم اصلا خوب نیست، حذفش کن»
plus «مقایسه کن با نسخه رفرنس».

Pushed as **`40f74a3`** (`394cb85..40f74a3`, `mmdverse/m-agent@main`).

---

## 1. Why it lagged (measured, not guessed)

`engine.ts` baked a glyph sprite per **(character, ink, alpha, size)** with a *continuous* size and
per-glyph lighting. On a real device that means a brand-new `<canvas>` plus a `fillText` +
`measureText` for almost every glyph of every frame.

Measured on a 4× CPU-throttled Chromium against the old build (`:5177` lab page, 1564 glyphs):

```
sprites 2502 → 2664 → 2783 → 2886   (growing, cache capped at 4000, i.e. never hit)
glyphs  1564   rings 18   quality 0.75   fps 1
```

So the phone was allocating several thousand canvases per second and repainting them — a GC
storm, not a layout problem.

### The fix

* `spriteFor()` is keyed by `(char, inkBucket, pxBucket)` only — `BUCKETS = [24, 48, 96, 160]`,
  `inkKey = ((r>>5)<<6) | ((g>>5)<<3) | (b>>5)`, cache cap 4000.
* Opacity is applied at draw time with `ctx.globalAlpha` (free) and reset after the loop.
* Ink, rim highlight, pointer highlight and pulse tint are now **buckets**, not continuous mixes.
* Measured after: **sprite count is constant (26–48) for the whole session**, `drawMs` 1.5–2.2 ms
  for the phone-size globe.

Second, independent cause of the *ugly* (and of extra cost): the raster ran at `dpr ≤ 2.5 ×
quality 0.75 ≈ 1.9×` and the browser stretched it back to 3× — the globe was permanently soft.
Now:

* `dpr` clamp raised to **3**, `mobileQuality` default **1**, `applyQuality` floor **1**: the canvas
  is always rasterised at the real device pixel ratio.
* A slow device now loses **glyph density** (fewer rows, proportionally bigger type), never
  resolution — sparser reads as intentional, blurred reads as broken.
* The controller is **time based** (`slowMs > 700 ms`), not frame based: at 6 fps a
  "40 slow frames" rule needs seven seconds to react.
* `2nd` stage, only if density is already at the floor: `quality` may drop to 0.85.

## 2. Look rebuild against the reference

Reference crop (`reactbits pro`, "IDEAS IN ORBIT"): rows that *fill* their pitch, near-uniform
type size, mild height taper + strong horizontal squeeze at the silhouette, flat lighting, a dim
indigo back face, tightly staggered rows.

| knob | before | now (hero 368) |
|---|---|---|
| `bands` | 17 | **13** |
| `glyphScale` | 0.8 | **1.14** (letters fill the row) |
| `tilt` | 24° | **26°** |
| `perspective` | 0.34 | **0.28** |
| `backOpacity` | 0.13 (muted grey) | **0.34**, ink `#8A86D8` (indigo) |
| `letterSpacing` | 0 | −0.03 |

Engine/layout changes behind those numbers:

1. **Depth only gently changes type size** — `Math.pow(p.scale, 0.35)` instead of `p.scale`. The
   old linear factor blew the equator up to twice the polar size, which read as "text floating in
   front of a ball" and made rows collide.
2. **Silhouette taper** — `squash = 0.30 + 0.70·facing^0.5`, `shrink = 0.84 + 0.16·facing^0.6`,
   and glyphs with `facing < 0.1` or `squash < 0.34` are skipped: the rim was a fence of
   full-size letters poking out of the circle, now it is a thin fading band.
3. **Flat key light** — light strength scaled to 0.3, front alpha `0.82 + 0.18·lit`. The old
   upper-left key carved a bright top and a grey bottom out of the near hemisphere.
4. **Staggered rings** — `ringPhase[i] = i·0.78` on build. Every row used to start at longitude 0,
   so the globe read as a stack of aligned rows on a cylinder instead of text wrapped on a sphere.
5. **Rows stop short of the poles** (`span = 0.92` in `layout.ts`) — the polar caps stay open
   instead of collapsing into a knot.
6. Back face is a dim indigo and the same size taper applies, so it sits *behind* the front rows.

Live globe (under the message card, 184 px): `bands 8`, `glyphScale 1.02`, `spacing 1.04`,
`tilt 30°`, `backOpacity 0.34` — long step titles were crowding at 9 bands / 1.16.

Light theme got its own pair: front `#1B2140`, back `#8C89C8`.

## 3. Spuntino

Gone: the `@font-face` block in `src/styles/index.css`, `fontFamily`/`fontWeight` from both
`MOrbitalCore` mounts, `frontend/public/fonts/` and `frontend/dist/fonts/` (deleted in git).
`grep -rn Spuntino frontend/src` → clean.

## 4. Verification

| check | result |
|---|---|
| `npx tsc -b` | clean |
| `npx vitest run` | **69/69** |
| `npm run build` | ok (790.79 kB / 250.17 kB gz) |
| `scripts/orb-agent-e2e.py` | `ok:true` — 5/5 incl. `globe_implodes_when_the_turn_ends` |
| `scripts/mobile-keyboard-e2e.py` | `ok:true` — keyboard closes on send |
| sprite cache | constant 26–48 (was 2502 → 2886 growing) |
| console errors | none in any run |

Screenshots: `frontend/orb-shots/46-home-final.png` (dark phone), `47-home-light-final.png`
(light), `ORB_BEFORE_AFTER_2026-12-30.png` (reference | ours, side by side).

## 5. Honest limits

The sandbox Chromium has **no GPU**: canvas rasterisation is software here, so its `frameMs` is
dominated by the compositor and is not a phone number (a 441-glyph globe measured 6–9 fps at 4×
CPU throttle *in software*, while the same work is GPU-blended on a device). What is provable
here is the part that was actually broken: sprite churn is gone, the per-frame work is now a flat
`drawImage` loop over ~440 transformed sprites, resolution is device-exact, and the density
controller now reacts in under a second if a device still struggles.

Dev harness kept for future measurement: `frontend/orb-perf.html?box=257` (one globe, nothing
else on the page) — `window.__perf.stats()` returns `glyphs, rings, quality, sprites, fps,
drawMs, stepMs, frameMs, density, resizes`.
