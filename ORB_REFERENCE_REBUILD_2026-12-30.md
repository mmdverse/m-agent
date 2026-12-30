# Orb — surface-tangent glyphs + visual reference match (2026-12-30, round 4)

Side-by-side (reference vs hero, plus three reference angles vs three rotation moments):
`ORB_REFERENCE_COMPARISON_2026-12-30.png`.

## What the user clarified

The three angle screenshots were to study the **shape of the globe and how letters lie on it
from different angles** — their Customize-panel numbers were *not* a config to copy. The
previous round mistakenly adopted those numbers verbatim; this round tunes by visual
comparison instead, and keeps the user's `mamad , just.a.dev ·` hero text.

## The real cause of "letters standing on the globe"

In the reference every glyph is **painted flat onto the sphere**: its angle follows the true
projected tangent of its latitude circle at that exact longitude, and its width is
foreshortened by that tangent's projection onto the screen — `sqrt(1 − tz²)`. At the limb
the tangent points away from the viewer, so the letter collapses into a sliver lying along
the silhouette, never a full-width rotated glyph sticking up like a fence.

Our previous code used a rough `squash` based on surface normal `nz` and clamped the tangent
angle with `tanh`. That left letters at 60° of rotation still at ~75% of their width, which
is exactly the "standing on their heads" look. Now `engine.ts` computes the analytic 3D
tangent `T = (cosθ, 0, −sinθ)` rotated by the same transform as the glyph, and:

- `angle = atan2(−Tv.y, Tv.x)` (front) — genuinely continuous with the curved ring, no clamp;
- `squash = 0.24 + 0.76 · sqrt(1 − (Tv.z/|Tv|)²)` — physical foreshortening along the letter's
  reading direction, plus a soft limb fade for hair-thin slivers;
- far hemisphere folds the tangent back by π, mirrors the deviation and uses `ring.revUnits`,
  so back words stay flat, upright and forward-reading (no 180° flip or reversed letters).

`math3d.ts` keeps the pole out of the viewing cone (`AXIS_LEAN = 0.36`) so rings never turn
into a bullseye with a hole, while the screen-plane tilt gives the reference's ~19° row slope.

## Visually tuned parameters (not copied from the panel)

Hero: `bands 13 · glyphScale 0.54 · spacing 0.82 · letterSpacing 0.10 · tilt 55 ·
size 0.92 · perspective 0.30 · rim 0.35 · front #FFFFFF · back #7C5CFF ·
backOpacity 0.28 · fontWeight 600 · spin 0.035 (30% slower) · flow −0.20`.
Chat globe: same with `bands 9 · glyphScale 0.58 · spin 0.0315`.
Adaptive density thins rows at *constant type size*, so a slow device never gets oversized,
overlapping letters.

## Other requested work (still in place from the previous round)

- Persian/Arabic words stay whole and properly shaped (`ctx.direction = 'rtl'`), with RTL word
  order reversed for visual left-to-right reading — `اخبار` no longer splits into `ر ا ب خ ا`.
- Chat globe phrases are distilled from the whole turn (request, tool names, files, URLs,
  numbers, reasoning/answer headings, events, status), not just titles.
- Waves: crisp Gaussian crest + soft trailing halo, continuous shear across the impact point.
- After keyboard close: staggered card/orb bloom (scale, y, rotation + engine alpha/size bloom
  and birth wave); `ResizeObserver`-driven smooth `scrollTop` follow as the answer card grows.

## Verification

- `npx tsc -b` clean; `npx vitest run` 79/79.
- `npm run build`, `scripts/orb-agent-e2e.py` `ok: true`, `scripts/mobile-keyboard-e2e.py` `ok: true`.
- Sprite buckets stay bounded after warm-up; full device `dpr` retained (no blur traded for speed).
