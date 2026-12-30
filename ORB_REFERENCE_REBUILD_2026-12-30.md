# Orb — reference-angle rebuild, waves, RTL, chat content & entrance (2026-12-30, round 3)

Side-by-side (three reference angles + our hero and three rotation moments):
`ORB_REFERENCE_COMPARISON_2026-12-30.png`.

## What the three new reference screenshots revealed

The Customize panel exposed the actual reference defaults, which we adopted:
`Bands 15 · Glyph Scale 0.59 · Spacing 0.80 · Letter Spacing 0.115em · Font Weight 600 ·
Tilt 57 · Size 0.90 · Perspective 0.30 · Rim 0.71 · Back #7C5CFF · Back Opacity 0.34 ·
Flow −0.25 · Spin 0.05`.

More importantly, the *geometry* was wrong in earlier rounds: our `tilt` leaned the polar
axis toward the viewer (with yaw that produced a bullseye hole in the middle), and we had
pasted a flat 18° `roll` on top. In `math3d.ts` the transform is now:
spin around the globe's own polar axis (Y) → small fixed depth lean (X) → screen-plane tilt
(Z, `tilt * 0.34`). The pole never points at the camera, so parallel rows fill the whole
sphere and slope uniformly, matching every reference angle without any artificial roll.

## Fixes explicitly requested

1. **No 90° flip / no reversed back words.** Removed the `roll` hack and the raw per-glyph
   `atan2` tangent (which degenerates at the silhouette and flips 180° on the back).
   Each ring now has an analytic, phase-independent front-tangent angle (`ringBaseAngles`);
   per-glyph deviation is smoothly bounded with `1.15·tanh(dev/1.15)` and mirrored on the
   far hemisphere. Back-face glyphs use `ring.revUnits` (reversed phrase units), so words
   on the purple hemisphere read forward instead of backwards, and a soft limb fade hides
   the front/back hand-off.
2. **Globe rotation 30% slower.** `spin 0.05 → 0.035` on the hero, `0.045 → 0.0315` in chat.
3. **Persian/Arabic in the chat globe.** `tokenizeStream` keeps each RTL *word* as one unit
   and reverses contiguous RTL runs for visual left-to-right order. Sprites are baked with
   `ctx.direction = 'rtl'` and `fillText` on the whole word, so joining/shaping is intact
   (`اخبار` no longer falls apart into `ر ا ب خ ا`). RTL units are trimmed 0.78× so tall
   Persian ascenders stay inside their band. New unit tests cover this.
4. **Richer dynamic chat content.** `composeRichPhrases` harvests the user's request, segment
   titles/tools/bodies/payloads, backend events, reasoning headline, answer headings/bullets,
   file names, URLs/domains, numeric metrics, model and localized status; ranks and dedupes
   them into one short phrase per ring (15 bands), debounced with `useSteadyText`.
5. **Redesigned waves.** `pulses.ts`: a crisp Gaussian crest with a soft trailing halo,
   continuous shear across the impact latitude (no ±1 sign jump), lower twist/swell bounds.
   Cleaner motion targets and a gentle birth wave on mount.
6. **Dynamic orb entrance after keyboard close.** The live card and orb enter with staggered
   easing (card first, then orb springing from scale 0.48 / y 20 / −6° to rest) while the
   engine adds its own alpha + size bloom and a birth wave — no abrupt pop.
7. **Auto-scroll with card growth.** A `ResizeObserver` on the messages column drives an rAF
   lerp on `scrollTop` while the live card grows, so the expanding answer never pushes the
   orb out of focus with a jump. Scrolling up cancels the follow.

## Performance (unchanged guarantees)

Sprite buckets stay bounded (12–106 canvases, constant after warm-up), `dpr` remains at full
device resolution, and adaptive density thins rows at *constant type size* (the old
`effCfg` multiplied `glyphScale` inversely and doubled the letters — fixed). Headless
software Chromium at 390×844 @3×, autoQuality on: ~424–670 glyphs, `drawMs ≈ 2.7–3.1 ms`,
`fps 29–33` (software renderer; real phones with GPU are significantly faster).

## Honest remaining differences

The reference uses a dedicated condensed display face and its own latitude spacing; we use
the system 600-weight face with measured advances, so letter bowls and rim curvature differ
slightly (visible in the side-by-side). The hero keeps the user's `mamad , just.a.dev ·`
identity rather than swapping in `IDEAS IN ORBIT ·`.

## Verification

- `npx tsc -b` clean; `npx vitest run` **79/79** (new tests: RTL word units, rich phrase
  extraction, transform contract, continuous ring budget).
- `npm run build` 796.54 kB / 252.37 kB gz.
- `scripts/orb-agent-e2e.py` `ok: true` (5/5, no console errors, `mobile_orb_box 257×257`,
  `globe_implodes_when_the_turn_ends`).
- `scripts/mobile-keyboard-e2e.py` `ok: true`.
