/**
 * The words on the chat globe.
 *
 * The home-page globe always says the same thing; the chat globe tells the story of the turn.
 * Instead of using only step titles, `composeRichPhrases` harvests *everything* the turn
 * produces — the user's request, tool names, file paths, URLs/domains, numbers/metrics,
 * reasoning headlines, answer headings and bullet points, events, and the model/status —
 * ranks it, and distils it into short lines that stay readable on a small sphere.
 *
 * Every phrase change rebuilds the glyph field, so updates are coalesced with `useSteadyText`.
 */
import { useEffect, useRef, useState } from 'react'
import type { Event, Lang, Message, MessageSegment, Segment } from '../types'

/** Titles we never want to see orbiting: empty, or a bare status. */
const NOISE = /^(ok|done|running|info|skipped|error|\.+|\d+\s*step\(s\)|revision\s+\d+|.*(?:VERIFIED|PARTIALLY):.*)$/i
const RTL_CHARS = /[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]/

export function tidyTitle(raw: string | undefined | null, max = 24): string {
  if (!raw) return ''
  let t = String(raw)
    .replace(/[\r\n\t]+/g, ' ')
    .replace(/[*_`#>]+/g, '')
    .replace(/^[-–—•\d.)\s]+/, '')
    .replace(/\s+/g, ' ')
    .trim()
    // bare commas read as noise on the rings (separators are the middot)
    .replace(/\s*,\s*/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (NOISE.test(t)) return ''
  t = clipWords(t, max)
  return t
}

/** Word-boundary truncation that also works for Persian (no mid-word slicing). */
export function clipWords(text: string, max: number): string {
  const t = text.trim()
  if (t.length <= max) return t
  // Prefer the last whitespace/hyphen/slash boundary before max.
  const cut = Math.max(t.lastIndexOf(' ', max), t.lastIndexOf('/', max), t.lastIndexOf('-', max))
  return (cut >= Math.floor(max * 0.55) ? t.slice(0, cut) : t.slice(0, max)).trimEnd() + '…'
}

/** Last meaningful line of a reasoning stream — the model's current headline. */
export function thinkingHeadline(reasoning: string | undefined, max = 24): string {
  if (!reasoning) return ''
  const lines = reasoning.split(/[\n.!?]+/).map(l => l.trim()).filter(l => l.length > 12)
  return lines.length ? tidyTitle(lines[lines.length - 1], max) : ''
}

/** Normalise a tool identifier into something readable: `web_search` → `WEB SEARCH`. */
export function toolLabel(tool: string | undefined): string {
  if (!tool) return ''
  const clean = tool.split(/[./:]/).pop() || tool
  return clean
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .toUpperCase()
}

/** Pull concrete signals (files, domains, numbers, headings, quoted text) out of prose. */
export function extractSignals(text: string | undefined): string[] {
  if (!text) return []
  const out: string[] = []
  const push = (s: string) => { if (s) out.push(s) }
  // file names / paths
  for (const m of text.matchAll(/[\w./-]+\.(?:py|ts|tsx|js|jsx|md|json|docx|pdf|png|jpe?g|csv|html|css|sh|yml|yaml|txt)\b/gi)) {
    const p = m[0].replace(/^\.\//, '').replace(/^.*\//, '')
    if (p.length > 3) push(p)
  }
  // domains (skip common noise)
  for (const m of text.matchAll(/https?:\/\/([^\s`"')]+)/gi)) {
    const d = m[1].replace(/^www\./, '').replace(/[.,;:]+$/, '')
    if (d && !/^(localhost|127\.0\.0\.1)$/.test(d)) push(d)
  }
  // markdown headings / bold lead-ins / bullet items
  for (const line of text.split(/\n/)) {
    const h = line.match(/^\s*(?:#{1,4}\s*|\*\*|[-–—•]\s+)(.+?)(?:\*\*)?\s*$/)
    if (h && h[1].length > 3) push(tidyTitle(h[1], 24))
  }
  // numeric facts: "3 results", "5 steps", "200 OK", "12 ms"
  for (const m of text.matchAll(/\b(\d{1,4}\s*(?:results?|files?|steps?|ms|seconds?|items?|lines?|OK|%))\b/gi)) {
    push(m[1])
  }
  // first sentence of the answer (the real topic, not a generic status)
  const first = text.split(/[\n.!?。؟]+/).map(s => s.trim()).find(s => s.length > 16)
  if (first) push(tidyTitle(first, 26))
  return out
}

export interface RichOrbInput {
  segments?: ReadonlyArray<Segment | MessageSegment>
  events?: ReadonlyArray<Event>
  streamText?: string
  reasoningText?: string
  messages?: ReadonlyArray<Message>
  status?: string
  model?: string
  lang?: Lang
  limit?: number
}

function normKey(s: string): string {
  return s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')
}

/**
 * Distil the entire turn into one short phrase per ring band.
 * Ranking favours concrete nouns, titles and tools over generic status words.
 */
export function composeRichPhrases(input: RichOrbInput): string[] {
  const {
    segments = [], events = [], streamText = '', reasoningText = '',
    messages = [], status = '', model = '', lang = 'en', limit = 15,
  } = input
  const phrases: { text: string; score: number }[] = []
  const seen = new Set<string>()
  const add = (raw: string | undefined | null, score: number, max = 24) => {
    const t = tidyTitle(raw, max).replace(/\bstep\(s\)\b/gi, 'steps')
    if (!t || NOISE.test(t)) return
    const k = normKey(t)
    if (!k || seen.has(k)) return
    // drop short strings already contained in a longer phrase we kept
    for (const kept of seen) {
      if (kept.length > 4 && (kept.includes(k) || (k.length > 4 && k.includes(kept)))) return
    }
    seen.add(k)
    phrases.push({ text: t, score })
  }

  // 1. The user's request — the single best anchor for what this turn is about.
  const lastUser = [...messages].reverse().find(m => m.role === 'user')
  if (lastUser?.content) {
    const clean = lastUser.content.replace(/[\r\n]+/g, ' ')
    add(clipWords(clean, 28), 100, 28)
  }

  // 2. Segment titles, tools and payload signals (most recent first — recency wins).
  const segs = [...segments]
  segs.forEach((s, i) => {
    const recency = 40 + i * 2
    add(s.title, recency + 14)
    if ('tool' in s && s.tool) add(toolLabel(s.tool), recency + 10)
    if ('body' in s && s.body) {
      for (const sig of extractSignals(s.body).slice(0, 3)) add(sig, recency + 12)
    }
    if ('payload' in s && s.payload) {
      const flat = Object.values(s.payload).filter(v => typeof v === 'string').join(' ')
      for (const sig of extractSignals(flat).slice(0, 2)) add(sig, recency + 8)
    }
  })

  // 3. Event messages and tool names (real backend activity).
  for (const ev of events.slice(-30)) {
    if (ev.tool) add(toolLabel(ev.tool), 42)
    if (ev.message && ev.message.length < 220 && !/^\s*[\[{]/.test(ev.message)) {
      add(ev.message, 24, 22)
      for (const sig of extractSignals(ev.message).slice(0, 2)) add(sig, 34)
    }
  }

  // 4. Live reasoning and answer streams — headings, bullets, files, first sentence.
  add(thinkingHeadline(reasoningText), 62)
  for (const sig of extractSignals(reasoningText).slice(0, 4)) add(sig, 36)
  for (const sig of extractSignals(streamText).slice(0, 8)) add(sig, 58)

  // 5. Run metadata and status tail.
  if (segments.length) add(`${segments.length} ${lang === 'fa' ? 'مرحله' : 'steps'}`, 20)
  if (model && model !== 'auto') add(toolLabel(model) || model, 18)
  add(status, 10)

  // Highest score first, then preserve a little of the chronological flow for the rings.
  const ranked = phrases.sort((a, b) => b.score - a.score).slice(0, limit)
  // A trailing separator keeps each ring's phrase distinct when it wraps around.
  return ranked.map(p => p.text + ' · ')
}

/** Compose the globe text from the parts a turn actually produces (legacy single-string API). */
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
  const push = (raw?: string) => {
    const t = tidyTitle(raw)
    if (t) parts.push(t)
  }
  if (steps && steps > 0) push(`${steps} step${steps === 1 ? '' : 's'}`)
  if (revision && revision > 1) push(`revision ${revision}`)
  for (const t of titles.slice(-limit)) push(t)
  push(headline)
  push(tail)
  const text = parts.join(' · ').trim()
  return text ? text + ' · ' : ''
}

/** Debounce a text source for the globe: follow it, but only after it settles. */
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

/** Legacy one-line-per-ring composer (kept for callers that only have titles). */
export function composeRingLines(opts: {
  titles: (string | undefined)[]
  steps?: number
  revision?: number
  tail?: string
  limit?: number
}): string[] {
  const { titles, steps, revision, tail, limit = 5 } = opts
  const lines: string[] = []
  const push = (raw?: string) => {
    const t = tidyTitle(raw)
    if (t) lines.push(t)
  }
  push(steps && steps > 0 ? `${steps} step${steps === 1 ? '' : 's'}` : '')
  if (revision && revision > 1) push(`revision ${revision}`)
  for (const t of titles.slice(-limit)) push(t)
  push(tail)
  return lines.map(l => l + ' · ')
}
