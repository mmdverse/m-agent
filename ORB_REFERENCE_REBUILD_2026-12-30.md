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

## Round 6 (2026-12-30) — bigger hero letters, free rotation, vertical waves, row-swap

Four user-directed changes on top of the round-5 look:

1. **Hero type size**: homepage globe `bands 13 → 11`, `glyphScale 0.54 → 0.64` — two rows
   removed, remaining letters visibly larger (`fontPx 13.26 → 18.57` at 390×844 dpr3).
2. **Free rotation**: vertical drag now pitches the globe over its poles (any direction),
   with flick momentum and gentle decay; the old tilt spring-back is gone. `pointOnGlobe`
   inverts the pitch first, so hits stay truthful at any orientation.
3. **Vertical waves**: `PulseField` redesigned — the wavefront sweeps in *latitude* from the
   impact row towards **both poles at once** (a middle tap travels up and down
   simultaneously), lifting whole rows (`swell`, rows rise off the coating) and lighting
   them; the old horizontal twist is reduced to a light shear. Longitude no longer matters:
   a full ring reacts together.
4. **Row-swap on text change** (chat + all globes): instead of a global dissolve, the engine
   keeps the previous field and rolls a crest down the rings — rows above the crest already
   show the new wording, rows below still show the old one, and the crest row lifts and
   lights as it flips (`SWAP_MS 1000`, pairs 1:1 with `latitude01`; falls back to the
   dissolve when row counts differ, e.g. adaptive density drop).

Verification: `tsc -b` clean; `vitest` **84/84** (rewritten vertical pulse suite + geometry);
`scripts/orb-wave-check.py` `ok: true` — wave fires, whole rows move together
(`lit_row_spread 0.0`), travels down the rows, decays to rest;
`scripts/orb-round6-check.py` `ok: true` — hero 11 bands, pitch 1.43 rad **stays** (no
spring-back), counter-drag returns, swap crest sweeps 0→15 rows monotonically;
`scripts/orb-agent-e2e.py` `ok: true` (9/9, 4 live text changes through the new swap path,
no console errors); `scripts/mobile-keyboard-e2e.py` `ok: true`.

## Round 6b (2026-12-30) — softer-but-stronger waves, Latest-pill bump fix

- **Wave feel** (user: «ملایم‌تر ولی محسوس‌تر»): pulse defaults `strength 0.55 → 0.7`,
  `duration 1900 → 2800 ms`; `WAVE_WIDTH 0.48 → 0.6` (wider, softer crest), halo 0.22 → 0.30,
  `SWELL_GAIN 0.055 → 0.085` (a clearly visible lift), energy gain 1.55 → 1.9. Agent-side
  pulses retimed to the slower clock (stream waves 2.6 → 3.4 s, birth 1.3 → 1.7 s, text
  swap 1.0 → 1.3 s, crest lift 0.085 → 0.105 + pop 1.12). Hero `pulseStrength 0.75 → 0.9`,
  chat 0.7 → 0.85.
- **Latest-pill bump** (user screenshot: زائده بالای باکس پرامپت): the chip was laid out in
  flow with `-mb-9 z-10` under the composer (`z-20`) — only its top 4 px peeked out as a
  bump. Now a height-zero wrapper (`relative h-0 z-30`) anchors the chip absolutely above
  the bar (verified gap 16 px, `65-latest-pill-floats.png`); no layout shift, no bump.
- Checks: `orb-wave-check` ok (crest leaves the origin row), `orb-round6-check` ok (new
  `latest_pill_fully_above_composer` regression), `orb-agent-e2e` 9/9 ok, mobile-keyboard ok.

## Round 7 (2026-12-30) — even row spacing, covered poles, readable back hemisphere

- **Even spacing** (`layout.ts`): rows were spaced in equal steps of sin φ (screen height),
  so latitude gaps stretched towards the poles. Now rows step **evenly in latitude**
  (π/bands arcs along a meridian), giving identical row gaps from equator to poles and
  placing the first/last rows half a step from the poles. `latitude01` now equals the
  normalised latitude angle, so pulse origins and click hits stay aligned with the rows.
- **Poles covered** (`fontSizeFor`): band height = π/bands arc; the polar capFalloff taper
  is gone, so polar letters are the same size as equatorial ones and their height covers
  the caps (no empty hole). App scales rebalanced: hero `glyphScale 0.62` (fontPx ≈ 28 at
  390×844 dpr3), chat 0.52.
- **Readable back hemisphere** (`engine.ts`): replaced the blanket 180° flip with
  (a) east-axis negation on the far hemisphere so sprites are un-mirrored,
  (b) a per-glyph **upright rule** chosen from the projected up-axis sign (rows past the
  poles / after a free pitch no longer hang upside down), and
  (c) unit selection following that rule (`fwdUnits` when flipped, `revUnits` otherwise),
  so rows keep reading left-to-right and no per-glyph scramble appears at the seam.
  The 180° rotation preserves the quad determinant, so mirroring is impossible.
- Verification: `tsc` clean; `vitest` **87/87** (3 new latitude-spacing tests);
  `orb-wave-check` ok; `orb-round6-check` ok; `orb-agent-e2e` 9/9 ok; mobile-keyboard ok;
  screenshots `70-hero-even-spacing.png`, `71-back-hemisphere-upright.png`.

## Round 7b (2026-12-30) — the wave lifts rows one by one

User correction: the crest used to cover a wide band, so whole rows rose together. Now
`WAVE_WIDTH 0.6 → 0.16` rad (~half a row step): the crest lifts **one row** (at most two
adjacent ones at a row boundary), hands the lift to the next row as it travels, and a close
trailing glow (halo centre 0.55 → 0.35 rad behind the crest, spread 2.1 → 2.8) keeps the
motion continuous instead of a lonely point hopping. Verified: `crest_rows_early/late = 2`
(sampled at 0.2 steps — at most one/two adjacent rows carry energy), `lit_row_spread 0.0`
(a row still moves as one band along its longitude). Pulse tests 17/17 (two new: sequential
travel down rows, neighbouring-row falloff), `orb-wave-check` ok with a new
`crest_lifts_one_row_at_a_time` assertion; app e2e 9/9, round6 checks, build clean.

## Round 8 (2026-12-30) — no commas, half row gap, stable glyphs during rotation

- **No commas on the rings**: `tidyTitle` now strips bare commas (`, ` → space); the hero
  phrase is `mamad just.a.dev · ` (separator stays the middot). `taskText.test` 3/3.
- **Half the row gap**: `lineHeight` is the row-gap-in-letter-heights knob — `1 → 0.5` on
  both globes (hero glyphScale 0.62 → 0.31, chat 0.52 → 0.26 keeps the letter size
  identical; `fontSizeFor` clamp raised to 0.5). Rows and letters are the same size as
  round 7 (hero fontPx 28.26), the gap between rows is halved.
- **No more letter swaps while rotating**: the unit choice no longer follows the per-frame
  screen-space upright rule (which flips text at the glyph's own tangent plane seam);
  glyphs keep their stable sequence (`front → g.char`, back → `revUnits`), and the 180°
  orientation is applied purely to the projected quad. Rotation traces (yaw 0 → 6.1 rad,
  pitch over the pole) show the same glyph indices with the same characters throughout —
  no per-frame substitution, no scrambling; the seam sits in the limb fade.
  QA hook added: `engine.glyphTrace()` (+ handle + type).
- Verification: `tsc` clean, `vitest 88/88`, app e2e 9/9, round6 checks ok, wave-check ok,
  mobile-keyboard ok, build clean (`index-B847ELVM.js`). Shots `80..83`.
