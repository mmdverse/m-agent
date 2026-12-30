# Orb reference rebuild — 2026-12-30 (second pass)

The first "matches the reference" claim was wrong and was rejected. This pass fixed the
*structural* differences rather than sweeping knobs, and ships a side-by-side the user can
check themselves: `ORB_REFERENCE_COMPARISON_2026-12-30.png`.

## What was actually wrong with the previous build

1. **Rings were not filled.** `buildBands` laid whole copies of the phrase with a computed
   `slot`, leaving a gap at every copy boundary — the globe read as floating words, not as a
   wrapped line of type. Rings are now filled continuously by real character advance.
2. **Average glyph width was guessed.** The layout assumed `0.87 em` for every capital. Wide
   letters (`M`, `A`, `W`) ran into their neighbours, producing `MAMAMAMAD`. The engine now
   measures each character with `measureText` in em units (cached once per character and font)
   and hands the measurer to `buildField`; every glyph starts where the previous one ends.
3. **Depth grew front letters past their advance.** `depthSize = p.scale^0.35` enlarged front
   glyphs beyond the reserved slot; capped at `min(1, p.scale^0.5)`.
4. **The rows were horizontal and lowercase.** Reference rows all slope down to the right
   (~18°) in heavy condensed capitals. Added `roll` (view-space Z rotation in `transform()`),
   `condense` (baked into glyph sprites and their measured advances), `uppercase`, and
   `fontWeight 700`; `alternate` is off so every row runs the same way.
5. **The far hemisphere was grey and the rim was a fringe.** Reference back face is dim
   indigo (`#8064E8` at `backOpacity 0.17`), front is pure white. Tangent angle is now clamped
   to ±55° from the roll angle near the silhouette (the projected tangent collapses to a point
   at the edge and `atan2` used to flip wildly), and rim height/width taper together.

## Final parameters (hero 368 px / 257 px on phone, chat 184 px)

| | hero | chat |
|---|---|---|
| bands | 10 | 7 |
| glyphScale | 1.0 | 1.0 |
| tilt / roll | 8° / 18° | 8° / 18° |
| condense / letterSpacing | 0.72 / 0.03 | 0.72 / 0.03 |
| perspective / size | 0.20 / 0.92 | 0.20 / 0.92 |
| front / back / backOpacity | `#FFFFFF` / `#8064E8` / 0.17 | same |
| rim / uppercase | 0 / on | 0 / on |

Text remains the user's own `mamad , just.a.dev ·` on the hero; the chat globe keeps
`ringText` so each band carries a task title.

## Measured on the phone profile (390×844 @3×, headless software Chromium — relative only)

| mount | autoQuality | glyphs | rings | sprites | drawMs | fps |
|---|---|---|---|---|---|---|
| hero 257 @3× | on (adapted density 0.7) | 567 | 7 | 39 | 2.68 | 36 |
| hero 257 @3× | off (full density) | 806 | 10 | 39 | 3.41 | 27 |
| chat 184 @3× | on | 567 | 7 | 26 | 2.56 | 54 |

Sprite count stays flat (26–39) — the original sprite-churn lag fix still holds, and `dpr`
remains at full device resolution (no blur traded for speed). drawMs ≈ 2.5–3.4 ms.

## Honest remaining differences (visible in the side-by-side)

- **Phrase**: the reference says `IDEAS IN ORBIT ·`; the app uses the user's identity
  `mamad , just.a.dev ·`, so the letter rhythm differs even with identical geometry.
- **Typeface**: the reference is a dedicated condensed display face; the app compresses the
  system bold face to 0.72 horizontally, which is close in proportion but not identical in
  bowl/stroke shapes (no webfont is bundled, per the earlier Spuntino removal).
- **Silhouette**: the reference edge is a slightly tighter circle; the app's outer rows still
  fade a little more softly.

## Verification

- `npx tsc -b` clean, `npx vitest run` 72/72 (new tests cover continuous ring fill with real
  metrics, cyclic phrase wrap, uppercase stream, and the global glyph budget).
- `npm run build` 792.34 kB / 250.69 kB gz.
- `scripts/orb-agent-e2e.py` `ok: true` (5/5, `mobile_orb_box 257×257`,
  `globe_implodes_when_the_turn_ends`, no console errors).
- `scripts/mobile-keyboard-e2e.py` `ok: true`.
- Refreshed phone shots in `frontend/orb-shots/`.
