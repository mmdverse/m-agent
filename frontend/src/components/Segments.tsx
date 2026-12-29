import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  AlertTriangle, Brain, Check, ChevronDown, FileOutput, ListTree, MessageSquare,
  ShieldAlert, ShieldCheck, Wrench, X, Loader2,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { get } from '../services/api'
import { useApp } from '../stores/AppContext'
import type { Lang, Message, MessageSegment, Segment, SegmentKind } from '../types'

/**
 * The progressive trace of a turn, rendered inside the assistant bubble.
 *
 * One turn is still one message; the steps that produced it ride along as compact
 * segments (think → tool → recovery → verify → answer). The final answer stays the
 * body of the message; this is the receipt of how it got there. Failures and
 * recoveries are always visible, never swallowed.
 */

const COPY = {
  fa: {
    steps: 'مراحل اجرا', step: 'مرحله', tools: 'ابزار', failures: 'خطا',
    show: 'نمایش مراحل', hide: 'بستن مراحل', loading: 'در حال بارگذاری مراحل…',
    loadFailed: 'مراحل این اجرا قابل بازیابی نبود', none: 'مرحلهای ثبت نشده است',
    think: 'اندیشه', plan: 'نقشه', tool: 'ابزار', recovery: 'بازیابی', verify: 'بررسی',
    answer: 'پاسخ', artifact: 'خروجی', note: 'یادداشت', repair: 'ترمیم',
    running: 'در حال اجرا', ok: 'موفق', error: 'ناموفق', skipped: 'رد شد', info: 'اطلاع',
    verified: 'تأییدشده', partial: 'تأیید نسبی', unverified: 'تأییدنشده', failed: 'ناموفق',
  },
  en: {
    steps: 'Execution steps', step: 'step', tools: 'tools', failures: 'failures',
    show: 'Show steps', hide: 'Hide steps', loading: 'Loading steps…',
    loadFailed: 'The steps for this run could not be loaded', none: 'No steps recorded',
    think: 'Thinking', plan: 'Plan', tool: 'Tool', recovery: 'Recovery', verify: 'Check',
    answer: 'Answer', artifact: 'Output', note: 'Note', repair: 'Repair',
    running: 'Running', ok: 'Done', error: 'Failed', skipped: 'Skipped', info: 'Info',
    verified: 'Verified', partial: 'Partial', unverified: 'Unverified', failed: 'Failed',
  },
} as const

const ICONS: Record<SegmentKind, LucideIcon> = {
  think: Brain, plan: ListTree, tool_call: Wrench, tool_result: Wrench,
  recovery: AlertTriangle, verify: ShieldCheck, artifact: FileOutput,
  answer: MessageSquare, note: MessageSquare, repair: Wrench,
}

const toneOf = (kind: SegmentKind, status: string): string => {
  if (status === 'error') return 'var(--err)'
  if (status === 'running') return 'var(--accent)'
  if (kind === 'recovery') return 'var(--warn, #D8A657)'
  if (kind === 'repair') return status === 'ok' ? 'var(--ok, #4FB477)' : 'var(--warn, #D8A657)'
  if (kind === 'verify') return status === 'ok' ? 'var(--ok, #4FB477)' : 'var(--warn, #D8A657)'
  if (kind === 'tool_call') return 'var(--accent)'
  return 'var(--muted, #8A8F98)'
}

const verifyLabel = (status: string, body: string, lang: Lang): string => {
  const c = COPY[lang]
  if (!/VERIF|PARTIAL|UNVERIF/.test(body)) return ''
  if (/^VERIFIED/.test(body)) return c.verified
  if (/^PARTIAL/.test(body)) return c.partial
  if (/^UNVERIFIED/.test(body)) return c.unverified
  if (/^FAILED/.test(body)) return c.failed
  return ''
}

const verifyStateOf = (status: string, body: string): string => {
  if (/^VERIFIED/.test(body)) return 'ok'
  if (/^FAILED/.test(body)) return 'error'
  if (/^PARTIAL|^UNVERIF/.test(body)) return 'info'
  return status
}

const LABEL_KEY: Record<SegmentKind, 'think'|'plan'|'tool'|'recovery'|'verify'|'answer'|'artifact'|'note'|'repair'> = {
  think: 'think', plan: 'plan', tool_call: 'tool', tool_result: 'tool', recovery: 'recovery',
  verify: 'verify', answer: 'answer', artifact: 'artifact', note: 'note', repair: 'repair',
}
const label = (kind: SegmentKind, lang: Lang): string => COPY[lang][LABEL_KEY[kind]]

const duration = (ms?: number) => (ms && ms >= 1 ? `${ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : Math.round(ms) + 'ms'}` : '')

const Row: React.FC<{ seg: Segment; lang: Lang; live?: boolean }> = ({ seg, lang, live }) => {
  const [open, setOpen] = useState(false)
  const state = seg.kind === 'verify' ? verifyStateOf(seg.status, seg.body || '') : seg.status
  const tone = toneOf(seg.kind, state)
  const Icon = ICONS[seg.kind] || MessageSquare
  const hasBody = Boolean((seg.body || '').trim())
  const alwaysOpen = seg.kind === 'recovery' || seg.kind === 'repair' || state === 'error'
  const expanded = open || alwaysOpen
  return (
    <div data-testid="segment-row" data-kind={seg.kind} data-status={state}
      className="rounded-lg transition-colors">
      <button type="button" onClick={() => hasBody && setOpen(v => !v)}
        className={`w-full flex items-start gap-2 text-start px-1.5 py-1 rounded-lg ${hasBody ? 'hover:bg-[color-mix(in_srgb,var(--accent)_8%,transparent)] transition cursor-pointer' : 'cursor-default'}`}>
        <span className="mt-[3px] shrink-0" style={{ color: tone }}>
          {state === 'running'
            ? <Loader2 size={12} className="animate-spin"/>
            : state === 'error' ? <ShieldAlert size={12}/> : <Icon size={12}/>}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-1.5">
            <span className="text-[10px] tracking-lux uppercase shrink-0" style={{ color: tone }}>
              {label(seg.kind, lang)}
            </span>
            <span className="text-[11.5px] leading-snug break-words flex-1 text-[var(--text-2,inherit)]">{seg.title}</span>
            {live && state === 'running' && <span className="w-1 h-1 rounded-full pulse-dot shrink-0" style={{ background: tone }}/>}
          </span>
          {seg.kind === 'verify' && verifyLabel(state, seg.body || '', lang) && (
            <span className="text-[10px] muted">{verifyLabel(state, seg.body || '', lang)}</span>
          )}
        </span>
        <span className="shrink-0 flex items-center gap-1.5 pt-[1px]">
          {duration(seg.duration_ms) && <span className="text-[10px] muted font-mono">{duration(seg.duration_ms)}</span>}
          {state === 'ok' && seg.kind !== 'verify' && <Check size={11} style={{ color: 'var(--ok, #4FB477)' }}/>}
          {state === 'error' && <X size={11} style={{ color: 'var(--err)' }}/>}
          {hasBody && <ChevronDown size={11} className={`muted transition ${expanded ? 'rotate-180' : ''}`}/>}
        </span>
      </button>
      <AnimatePresence initial={false}>
        {expanded && hasBody && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <pre className="mx-1.5 mb-1 mt-0.5 max-h-40 overflow-auto rounded-md surface px-2 py-1.5 text-[10.5px] leading-relaxed muted whitespace-pre-wrap break-words font-mono">
              {(seg.body || '').trim()}
            </pre>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

export const SegmentTrace: React.FC<{
  segments: Segment[]; live?: boolean; defaultOpen?: boolean; title?: string; className?: string
}> = ({ segments, live, defaultOpen = true, title, className = '' }) => {
  const { lang } = useApp()
  const c = COPY[lang]
  const [open, setOpen] = useState(defaultOpen)
  const rows = useMemo(() => segments.slice().sort((a, b) => a.seq - b.seq), [segments])
  const tools = rows.filter(r => r.kind === 'tool_call').length
  const failures = rows.filter(r => r.status === 'error').length
  if (!rows.length) return null
  return (
    <div data-testid="segment-trace" className={`rounded-xl surface overflow-hidden ${className}`}>
      <button type="button" onClick={() => setOpen(v => !v)}
        className="w-full flex items-center gap-2 px-2.5 py-1.5 text-[10px] hover:opacity-90">
        <span className="accent-text tracking-lux uppercase font-medium">{title || c.steps}</span>
        <span className="muted">{rows.length} {c.step}</span>
        {tools > 0 && <span className="muted">· {tools} {c.tools}</span>}
        {failures > 0 && <span style={{ color: 'var(--err)' }}>· {failures} {c.failures}</span>}
        {live && <span className="w-1 h-1 rounded-full pulse-dot" style={{ background: 'var(--accent)' }}/>}
        <ChevronDown size={11} className={`ms-auto muted transition ${open ? 'rotate-180' : ''}`}/>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <div className="px-1.5 pb-1.5 space-y-0.5">
              {rows.map(seg => <Row key={seg.segment_id || seg.seq} seg={seg} lang={lang} live={live}/>)}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

/** Collapsed summary embedded in a finished assistant message; expands to the real trace. */
export const MessageTrace: React.FC<{ message: Message; className?: string }> = ({ message, className = '' }) => {
  const { lang } = useApp()
  const c = COPY[lang]
  const runId = message.run_id || ''
  const digest = (message.metadata?.segments || []) as MessageSegment[]
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<Segment[] | null>(null)
  const [state, setState] = useState<'idle'|'loading'|'error'>('idle')

  const load = useCallback(async () => {
    if (!runId) return
    setState('loading')
    try {
      const res = await get(`/nextgen/turns/${encodeURIComponent(runId)}/segments`)
      setRows(Array.isArray(res?.segments) ? res.segments : [])
      setState('idle')
    } catch {
      setState('error')
    }
  }, [runId])

  useEffect(() => { if (open && rows === null && state === 'idle') load() }, [open, rows, state, load])

  const tools = digest.filter(d => d.kind === 'tool_call').length
  const failures = digest.filter(d => d.status === 'error').length
  if (!runId) return null

  return (
    <div className={`mb-2.5 ${className}`} data-testid="message-trace">
      <button type="button" onClick={() => setOpen(v => !v)}
        className="flex items-center gap-1.5 text-[10.5px] accent-text hover:opacity-80 rounded-lg">
        <ListTree size={11}/>
        {open ? c.hide : c.show}
        {digest.length > 0 && <span className="muted">
          · {digest.length} {c.step}{tools ? ` · ${tools} ${c.tools}` : ''}
        </span>}
        {failures > 0 && <span style={{ color: 'var(--err)' }}>· {failures} {c.failures}</span>}
        <ChevronDown size={11} className={`transition ${open ? 'rotate-180' : ''}`}/>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <div className="mt-1.5">
              {state === 'loading' && <div className="text-[10.5px] muted px-1 py-1">{c.loading}</div>}
              {state === 'error' && <div className="text-[10.5px] px-1 py-1" style={{ color: 'var(--err)' }}>{c.loadFailed}</div>}
              {rows && rows.length > 0 && <SegmentTrace segments={rows} className="!bg-transparent"/>}
              {rows && rows.length === 0 && <div className="text-[10.5px] muted px-1 py-1">{c.none}</div>}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
