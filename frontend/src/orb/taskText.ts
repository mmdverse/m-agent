/**
 * The words on the chat globe.
 *
 * The home-page globe always says the same thing; the chat globe tells you what is happening.
 * It is fed the real task titles (segment titles from the turn trace), the live thinking
 * headline, and a step counter — the same strings the trace panel shows, so the globe is a
 * status display and not decoration.
 *
 * Two things matter here:
 *  · the string must stay short enough to read on a sphere (a long title wraps into mush);
 *  · it must not change on every streamed token — every change rebuilds the glyph field and
 *    replays the dissolve, so updates are coalesced by `useSteadyText`.
 */
import { useEffect, useRef, useState } from 'react'

/** Titles we never want to see orbiting: empty, or a bare status. */
const NOISE = /^(ok|done|running|info|skipped|error|\.+)$/i

export function tidyTitle(raw: string | undefined | null, max = 24): string {
  if (!raw) return ''
  let t = String(raw)
    .replace(/[\r\n\t]+/g, ' ')
    // markdown noise: **bold**, `code`, leading bullets / hashes
    .replace(/[*_`#>]+/g, '')
    .replace(/^\s*[-–—•]+\s*/, '')
    .replace(/\s+/g, ' ')
    .trim()
  if (NOISE.test(t)) return ''
  if (t.length > max) t = t.slice(0, max - 1).trimEnd() + '…'
  return t
}

/** Last meaningful line of a reasoning stream — the model's current headline. */
export function thinkingHeadline(reasoning: string | undefined, max = 24): string {
  if (!reasoning) return ''
  const lines = reasoning.split(/[\n.!?]+/).map(l => l.trim()).filter(l => l.length > 12)
  return lines.length ? tidyTitle(lines[lines.length - 1], max) : ''
}

/** Compose the globe text from the parts a turn actually produces. */
export function composeTaskText(opts: {
  titles: (string | undefined)[]
  headline?: string
  steps?: number
  revision?: number
  tail?: string
  limit?: number
}): string {
  const { titles, headline, steps, revision, tail, limit = 3 } = opts
  const parts: string[] = []
  // "3 steps" and "3 step(s)" are the same thing said twice — collapse them, and never
  // repeat a title that already contains the next one.
  const norm = (t: string) => t.toLowerCase().replace(/[^a-z0-9]+/g, '')
  const push = (raw?: string) => {
    const t = tidyTitle(raw)
    const n = norm(t)
    if (!n) return
    for (const p of parts) {
      const pn = norm(p)
      if (pn === n || pn.includes(n) || n.includes(pn)) return
    }
    parts.push(t)
  }

  if (steps && steps > 0) push(`${steps} step${steps === 1 ? '' : 's'}`)
  if (revision && revision > 1) push(`revision ${revision}`)
  for (const t of titles.slice(-limit)) push(t)
  push(headline)
  // a status word adds nothing once the trace already names the final answer
  const statusWord = tail ? /^(thinking|executing|searching)$/i.test(tail.trim()) : false
  if (!(statusWord && parts.some(p => /final answer/i.test(p)))) push(tail)

  const text = parts.join(' · ').trim()
  // the trailing " · " is the separator the ring layout repeats between copies
  return text ? text + ' · ' : ''
}

/**
 * Debounce a text source for the globe: follow it, but only after it settles.
 * First value arrives immediately (no delay on mount).
 */
export function useSteadyText(source: string, delay = 520): string {
  const [steady, setSteady] = useState(source)
  const first = useRef(true)
  useEffect(() => {
    if (first.current) {
      first.current = false
      setSteady(source)
      return
    }
    const id = setTimeout(() => setSteady(source), delay)
    return () => clearTimeout(id)
  }, [source, delay])
  return steady
}

/**
 * One line per ring: the band layout gives every row its own phrase, so a turn reads like a
 * tracklist — `1 step · Synthesize greeting · final answer` — instead of one sentence
 * repeated on all fourteen rows.
 */
export function composeRingLines(opts: {
  titles: (string | undefined)[]
  steps?: number
  revision?: number
  tail?: string
  limit?: number
}): string[] {
  const { titles, steps, revision, tail, limit = 5 } = opts
  const lines: string[] = []
  const norm = (t: string) => t.toLowerCase().replace(/[^a-z0-9]+/g, '')
  const push = (raw?: string) => {
    const t = tidyTitle(raw)
    const n = norm(t)
    if (!n) return
    for (const l of lines) {
      const ln = norm(l)
      if (ln === n || ln.includes(n) || n.includes(ln)) return
    }
    lines.push(t)
  }

  push(steps && steps > 0 ? `${steps} step${steps === 1 ? '' : 's'}` : '')
  if (revision && revision > 1) push(`revision ${revision}`)
  for (const t of titles.slice(-limit)) push(t)
  const statusWord = tail ? /^(thinking|executing|searching)$/i.test(tail.trim()) : false
  if (!(statusWord && lines.some(l => /final answer/i.test(l)))) push(tail)

  return lines.map(l => l + ' · ')
}
