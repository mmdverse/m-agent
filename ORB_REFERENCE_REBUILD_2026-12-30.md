# Orb — exact surface-tangent geometry, chat globe lock, clean home (2026-12-30, round 5)

Side-by-side proof: `ORB_REFERENCE_COMPARISON_2026-12-30.png` — reference vs our same-phrase
harness, our app hero (`mamad , just.a.dev · `), and our live chat globe driven by a real turn.

## Official React Bits root cause

React Bits Pro's **Orbital Type** paints rings of text into an equirectangular canvas texture
and maps it onto a `SphereGeometry` (front ink + rim tint, mirrored back ink at `backOpacity`).
The letters lie flat because they are **part of the surface coating**, not independent glyph
sprites rotated toward the camera. Our earlier renderer drew each glyph with its own analytic
angle + `squash` and `tanh` clamps, so letters near the limb still stood up like hairs.

## The root geometry fix (no font/size/CSS knobs)

`math3d.tangentFrame(theta, phi)` now builds the exact orthonormal surface frame:

- `N = (sinθ cosφ, sinφ, cosθ cosφ)` — radial normal;
- `E = (cosθ, 0, −sinθ)` — longitude tangent (glyph horizontal / band direction);
- `L = (−sinθ sinφ, cosφ, −cosθ sinφ)` — latitude tangent (glyph vertical);
- `E × L = N` at every point, verified by unit tests across longitudes and latitudes.

Every glyph sits at a **constant tiny radial offset** `SURFACE_EPS = 0.003` (pulses move in
texture/phase space only, never lifting letters off the coating). `E` and `L` are rotated by
the same isometric `transform()` as the glyph position and projected analytically through the
same perspective projection; the two projected half-axes become an affine `ctx.setTransform`
map from the glyph sprite to the **exact tangent quad** on the sphere. Consequences, all
verified mathematically in `src/orb/math3d.test.ts`:

1. exact spherical position, 2. tangent plane with normal = radial vector, 3. horizontal =
longitude tangent and vertical = latitude tangent, 4. continuous orientation with position
(no 90° flip, no `atan2` discontinuity), 5. bands are continuous curved rings, 6. constant
tiny surface distance, 7. correct depth/occlusion and back-hemisphere (`p.front`, depth-sorted
order, `revUnits`, dim back ink, limb fade), 8. no overlaps or random rotation.

`TILT_GAIN = π/180` makes the `tilt` prop the true screen-plane lean (55° ≈ reference's row
slope), `AXIS_LEAN = 0.48` gives the reference's band curvature while keeping the pole out of
the viewing cone. Rim tint uses the **view-space** silhouette `hypot(pos.x, pos.y)/rPx`, so
compressed limb glyphs take the purple back ink instead of forming white hairs. `MIN_DENSITY`
is 0.85 so adaptive quality keeps the surface coating dense.

## Chat auto-scroll + globe lock

`ChatPage.tsx` uses one rAF owner of `scrollTop` with `lockedRef` as the single source of
truth. It keeps `[data-testid="live-orb"]` fully inside the scroll viewport (12 px margin)
while the card grows, using only the minimal scroll needed; `ResizeObserver` and live text/
timeline changes kick the loop. Integer-pixel stepping avoids the sub-pixel stall where a
fractional lerp can never move a snapped `scrollTop`. Every new turn re-engages the lock;
deliberate wheel-up / downward touch releases it, and the "Latest" pill restores it.

## Home page

Removed the three suggestion cards (`Check system health`, `Search latest AI news`,
`Generate a DOCX report`) and their now-unused imports.

## Verification (real screenshots + e2e, not build alone)

- `npx tsc -b` clean; `npx vitest run` **82/82** (3 new tangent-frame geometry tests).
- `npm run build` clean.
- `scripts/orb-agent-e2e.py` `ok: true` with new scroll-lock assertions:
  `mobile_auto_scroll_chases_growth: true` (`top_delta 470`, `max_overflow 499`),
  `mobile_globe_locked_in_view: true` (`visible_fraction 0.984`), no console errors,
  `orb_text_follows_the_task: true`, `globe_implodes_when_the_turn_ends: true`.
- `scripts/mobile-keyboard-e2e.py` `ok: true`.
- Hero (390×844 dpr3): `glyphs 974 · rings 13 · quality 1 · density 1 · fps 36 ·
  drawMs 3.37 · fontPx 13.26` — full device resolution retained (no blur traded for speed).
