/**
 * Streaming Markdown, plan V2 C-3 — "stable prefix + active tail".
 *
 * Plain explanation: writing a letter by re-copying the WHOLE letter cleanly
 * every time you add a word is madness. The paragraphs that are already
 * finished never get re-parsed; only the last sentence, refreshed on a rhythm
 * (not per token), is re-parsed. Very long answers keep a bounded render
 * window while streaming, with earlier paragraphs collapsed into one note.
 *
 * All logic here is pure + unit-testable; Markdown.tsx only wires it to React.
 */

/** Split markdown into fence-aware paragraphs: a blank line ends a paragraph
 *  UNLESS we are inside an unclosed ``` fence (a fence may contain blank lines).
 *  Each kept segment INCLUDES its trailing blank-line separator, so re-joining
 *  the segments always reproduces the original text exactly. */
export function fenceAwareParagraphs(text: string): string[] {
  const out: string[] = []
  let start = 0
  let fences = 0
  let i = 0
  const flush = (end: number) => {
    const seg = text.slice(start, Math.min(end + 2, text.length))
    if (seg.trim().length || out.length) out.push(seg)
    start = end + 2
  }
  while (i < text.length) {
    if (text.startsWith('```', i)) {
      fences += 1
      i += 3
      continue
    }
    if (text.startsWith('\n\n', i) && fences % 2 === 0) {
      flush(i)
      i += 2
      continue
    }
    i += 1
  }
  flush(text.length)
  return out
}

/** Stable prefix = every COMPLETE paragraph; the active tail = the last
 *  (still-growing) paragraph. The stable string is fence-safe by construction. */
export function splitStablePrefix(text: string): { stable: string; tail: string } {
  if (!text) return { stable: '', tail: '' }
  const parts = fenceAwareParagraphs(text)
  if (parts.length <= 1) return { stable: '', tail: text }
  const stable = parts.slice(0, -1).join('')
  const tailStart = stable.length
  return { stable, tail: text.slice(tailStart) }
}

/** Bounded render window while streaming: when there are more paragraphs than
 *  `maxParagraphs`, only the last `keep` are rendered and the rest collapse
 *  into one note. Cutting happens at fence-safe paragraph boundaries only. */
export function renderWindow(
  paragraphs: string[],
  maxParagraphs = 40,
  keep = 24,
): { hidden: number; visible: string[]; joined: string } {
  if (paragraphs.length <= maxParagraphs) {
    return { hidden: 0, visible: paragraphs, joined: paragraphs.join('') }
  }
  const visible = paragraphs.slice(-keep)
  const hidden = paragraphs.length - visible.length
  return { hidden, visible, joined: visible.join('') }
}

/** The rhythm gate: parse-refreshes happen every `ms`, never per token; the
 *  FINAL value always lands (trailing update) so nothing is ever lost. */
export function nextRhythmAt(now: number, lastAt: number, ms: number): { allow: boolean; waitMs: number } {
  const elapsed = now - lastAt
  if (elapsed >= ms) return { allow: true, waitMs: 0 }
  return { allow: false, waitMs: Math.max(1, ms - elapsed) }
}
