import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Copy, Clock, Sparkles, Check, Paperclip,
  ChevronDown, ArrowDown, Brain, Zap, FileText, OctagonX} from 'lucide-react'
import { get, post } from '../services/api'
import { errorText, watchTaskUntilDone, withFallbackMessage } from '../services/taskLifecycle'
import { useApp, useLive } from '../stores/AppContext'
import { Card, Modal } from '../components/UI'
import { Markdown, StreamingMarkdown } from '../components/Markdown'
import { MOrbitalCore } from '../orb/MOrbitalCore'
import { useAgentOrb } from '../orb/agentOrb'
import { composeRichPhrases, useSteadyText } from '../orb/taskText'
import PromptBar, { type PromptBarSource } from '../micro/PromptBar'
import SwarmCursor from '../reactbits/SwarmCursor'
import { ActivityPanel, TaskTimeline } from '../components/Timeline'
import { MessageTrace, SegmentTrace } from '../components/Segments'
import { ApprovalPanel } from '../components/Approvals'
import { AttachmentStrip, normalizeAttachments, type AttachmentInfo } from '../components/Attachments'
import type { Message } from '../types'

export const ChatPage: React.FC = () => {
  const { tr, lang, theme, clearStream, orbState, setActiveRunId, toast,
    activeConvId, setActiveConvId, messages, setMessages, providers, model, setModel,
    showActivity, setShowActivity, refreshConversations } = useApp()
  const dark = theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  // C-4: SwarmCursor cost guard. The renderer already pauses when the tab or the
  // card is not visible (IntersectionObserver + visibilitychange) and draws via
  // one GPU-instanced call; on small/weak devices the swarm is simply smaller.
  const swarmCount = useMemo(() => {
    const cores = (typeof navigator !== 'undefined' && navigator.hardwareConcurrency) || 4
    const smallScreen = window.matchMedia?.('(max-width: 640px)')?.matches ?? false
    return smallScreen || cores <= 4 ? 96 : 160
  }, [])
  const { events, streamText, reasoningText, segments } = useLive()
  const [busy, setBusy] = useState(false)
  const [runId, setRunId] = useState<string | null>(null)
  const [runOutcome, setRunOutcome] = useState<'completed' | 'error' | null>(null)
  const [runError, setRunError] = useState<string | null>(null)
  const [startedAt, setStartedAt] = useState<number>(0)
  const [elapsed, setElapsed] = useState(0)
  const [timeline, setTimeline] = useState<any>(null)
  const [showReason, setShowReason] = useState(true)
  const [atBottom, setAtBottom] = useState(true)
  const [copied, setCopied] = useState<string | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const atBottomRef = useRef(true)
  const followRaf = useRef(0)
  const fileRef = useRef<HTMLInputElement>(null)
  const uploadResolve = useRef<((files: string[]) => void) | null>(null)
  const fileMeta = useRef<Record<string, AttachmentInfo>>({})
  const busyRef = useRef(false)
  const runRef = useRef<string | null>(null)
  const runConversationRef = useRef<string | null>(null)
  const activeConvRef = useRef(activeConvId)
  activeConvRef.current = activeConvId
  const watchesRef = useRef(new Map<string, Promise<any>>())
  // Lock onto the globe for the whole turn: keep [data-testid="live-orb"] visible while
  // the live card grows. A single rAF loop owns scrollTop so nothing can fight it, and
  // toggling the lock off (`atBottom`) is the only way to break free.
  const lockedRef = useRef(true)
  const liveOrbRef = useRef<HTMLDivElement>(null)
  const syncFollow = useCallback(() => {
    const el = scrollRef.current
    if (!el || !lockedRef.current) { followRaf.current = 0; return }
    const max = Math.max(0, el.scrollHeight - el.clientHeight)
    const orb = liveOrbRef.current
    let target = max
    if (orb) {
      // Scroll only as far as needed to keep the globe fully inside the viewport with
      // a small breathing margin, so its bloom never gets clipped while the card grows.
      const view = el.getBoundingClientRect()
      const box = orb.getBoundingClientRect()
      const overshoot = box.bottom - (view.bottom - 12)
      const under = (view.top + 12) - box.top
      target = overshoot > 0 ? Math.min(max, el.scrollTop + overshoot)
        : under > 0 ? Math.max(0, el.scrollTop - under)
        : el.scrollTop
    }
    const diff = target - el.scrollTop
    // Browsers snap scrollTop to whole CSS pixels, so a sub-pixel lerp can stall forever.
    if (Math.abs(diff) < 1) { followRaf.current = 0; return }
    el.scrollTop += Math.sign(diff) * Math.max(1, Math.abs(diff) * 0.45)
    followRaf.current = requestAnimationFrame(syncFollow)
  }, [])
  const kickFollow = useCallback(() => {
    if (lockedRef.current && !followRaf.current) followRaf.current = requestAnimationFrame(syncFollow)
  }, [syncFollow])
  const scrollToBottom = useCallback(() => {
    lockedRef.current = true
    atBottomRef.current = true
    setAtBottom(true)
    if (followRaf.current) cancelAnimationFrame(followRaf.current)
    followRaf.current = requestAnimationFrame(syncFollow)
  }, [syncFollow])
  const onScroll = () => {
    const el = scrollRef.current
    if (!el) return
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 120
    // When locked, a programmatic scroll can briefly report >120px left while chasing
    // the bottom; only a deliberate user scroll-up (wheel/touch) releases the lock.
    if (lockedRef.current && near) { atBottomRef.current = true; setAtBottom(true) }
    if (!lockedRef.current) {
      atBottomRef.current = near
      setAtBottom(near)
    }
  }
  const releaseLock = useCallback(() => {
    lockedRef.current = false
    atBottomRef.current = false
    setAtBottom(false)
    if (followRaf.current) { cancelAnimationFrame(followRaf.current); followRaf.current = 0 }
  }, [])
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const unwheel = (e: WheelEvent) => { if (e.deltaY < 0) releaseLock() }
    let touchStartY = 0
    const ontouchstart = (e: TouchEvent) => { touchStartY = e.touches[0]?.clientY ?? 0 }
    const ontouchmove = (e: TouchEvent) => {
      if ((e.touches[0]?.clientY ?? 0) > touchStartY + 10) releaseLock()
    }
    el.addEventListener('wheel', unwheel, { passive: true })
    el.addEventListener('touchstart', ontouchstart, { passive: true })
    el.addEventListener('touchmove', ontouchmove, { passive: true })
    return () => {
      el.removeEventListener('wheel', unwheel)
      el.removeEventListener('touchstart', ontouchstart)
      el.removeEventListener('touchmove', ontouchmove)
    }
  }, [releaseLock])
  // Every new turn re-engages the globe lock, even if the user scrolled up previously.
  useEffect(() => {
    if (!busy) return
    lockedRef.current = true
    atBottomRef.current = true
    setAtBottom(true)
    kickFollow()
  }, [busy, kickFollow])
  useEffect(() => {
    if (messages.length) kickFollow()
  }, [messages.length, streamText, reasoningText, timeline, kickFollow])
  useEffect(() => {
    const node = contentRef.current
    if (!node || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(kickFollow)
    ro.observe(node)
    return () => {
      ro.disconnect()
      if (followRaf.current) { cancelAnimationFrame(followRaf.current); followRaf.current = 0 }
    }
  }, [kickFollow])
  useEffect(() => {
    if (!busy) return
    const id = window.setInterval(() => setElapsed(Math.floor((Date.now() - startedAt) / 1000)), 500)
    return () => clearInterval(id)
  }, [busy, startedAt])


  const finishRun = useCallback((id: string) => {
    if (runRef.current !== id) return
    runRef.current = null
    runConversationRef.current = null
    setRunId(null)
    setRunError(null)
    setBusy(false)
    busyRef.current = false
    setActiveRunId(null)
    clearStream()
    try { sessionStorage.removeItem('magent.activeRun') } catch { /* storage may be disabled */ }
  }, [clearStream, setActiveRunId])

  const watchRun = useCallback((id: string, conversationId: string) => {
    const existing = watchesRef.current.get(id)
    if (existing) return existing
    const promise = (async () => {
      const task = await watchTaskUntilDone({
        runId: id,
        getTask: runId => get(`/tasks/${runId}`),
        onRunning: () => setRunError(null),
        onError: (error, failures) => {
          // Keep watching through transient API/WebSocket failures.  The card
          // remains visible and says what is happening instead of disappearing.
          if (failures === 1 || failures % 10 === 0) {
            const message = `Unable to refresh task status; retrying… ${errorText(error)}`
            setRunError(message)
            if (failures === 1) toast(message, 'err')
          }
        },
      })
      const targetConversationId = conversationId || task.conversation_id || activeConvRef.current || ''
      if (targetConversationId) runConversationRef.current = targetConversationId
      if (task.error) {
        setRunError(task.error)
        toast(task.error.slice(0, 240), 'err')
      }

      // The task is terminal only when its persisted conversation has also been
      // loaded (or an explicit fallback error/result is shown).  Never clear the
      // live card just because the WebSocket sent task_done.
      let finalMessages: Message[] | null = null
      let reloadError: unknown = null
      if (targetConversationId) {
        for (let attempt = 0; attempt < 3; attempt += 1) {
          try {
            const conversation = await get(`/conversations/${targetConversationId}`)
            finalMessages = conversation.messages || []
            reloadError = null
            break
          } catch (error) {
            reloadError = error
            if (attempt < 2) await new Promise(resolve => setTimeout(resolve, 300 * (attempt + 1)))
          }
        }
      }
      // Do not overwrite a different conversation the user opened meanwhile.
      if (!targetConversationId || activeConvRef.current === targetConversationId) {
        if (finalMessages) setMessages(withFallbackMessage(finalMessages, task, id, reloadError))
        else setMessages(previous => withFallbackMessage(previous, task, id, reloadError))
      }
      if (reloadError) {
        const message = `Task finished, but the saved response could not be reloaded: ${errorText(reloadError)}`
        setRunError(message)
        toast(message, 'err')
      }
      refreshConversations().catch(() => {})
      return task
    })().finally(() => { watchesRef.current.delete(id) })
    watchesRef.current.set(id, promise)
    return promise
  }, [refreshConversations, setMessages, toast])

  // Reattach after a browser reload as well as after a normal SPA navigation.
  useEffect(() => {
    let saved: any = null
    try { saved = JSON.parse(sessionStorage.getItem('magent.activeRun') || 'null') } catch { /* ignore malformed state */ }
    if (!saved?.runId || runRef.current) return
    const id = String(saved.runId)
    const conversationId = String(saved.conversationId || '')
    runRef.current = id
    runConversationRef.current = conversationId || null
    setRunId(id)
    setRunError(null)
    setStartedAt(Number(saved.startedAt) || Date.now())
    setBusy(true)
    busyRef.current = true
    setActiveRunId(id)
    if (conversationId) {
      activeConvRef.current = conversationId
      setActiveConvId(conversationId)
    }
    watchRun(id, conversationId)
      .then(() => finishRun(id))
      .catch((e: any) => {
        const message = e.message || 'Unable to restore task'
        setRunError(message)
        toast(message, 'err')
      })
  }, [finishRun, setActiveConvId, setActiveRunId, toast, watchRun])

  const models = providers.flatMap(p => (p.models || []).filter((m: any) => m.enabled).map((m: any) => ({
    id: m.id, label: `${p.name} · ${m.display_name}`, default: m.is_default })))

  const send = async (override?: string, files?: string[]) => {
    // whatever started the turn (arrow key, suggestion card, shortcut), the mobile keyboard
    // should not stay up over the answer that is about to stream in
    if (typeof document !== 'undefined' && document.activeElement instanceof HTMLElement) {
      const el = document.activeElement
      if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') el.blur()
    }
    const content = (override ?? '').trim()
    const attachments = files ?? []
    if ((!content && !attachments.length) || busyRef.current) return
    const started = Date.now()
    busyRef.current = true
    setBusy(true); setStartedAt(started); setElapsed(0); setAtBottom(true); setRunError(null)
    clearStream()
    const local: Message = { id: 'tmp-' + Date.now(), role: 'user', content,
      metadata: { files: attachments.map(p => fileMeta.current[p] || { path: p }) },
      created_at: new Date().toISOString() }
    setMessages(prev => [...prev, local])
    let id: string | null = null
    let finishedCleanly = false
    try {
      const res = await post('/conversations/chat', {
        message: content, conversation_id: activeConvId, model_id: model === 'auto' ? null : model,
        auto_model: model === 'auto', attachments, stream: true,
      })
      const runId = String(res.run_id)
      id = runId
      runRef.current = runId
      runConversationRef.current = res.conversation_id
      activeConvRef.current = res.conversation_id
      setRunId(runId); setActiveRunId(runId); setActiveConvId(res.conversation_id)
      try {
        sessionStorage.setItem('magent.activeRun', JSON.stringify({
          runId, conversationId: res.conversation_id, startedAt: started,
        }))
      } catch { /* storage may be disabled */ }
      await watchRun(runId, res.conversation_id)
      finishedCleanly = true
      // Let the globe land on COMPLETED before the live card folds away — the settle
      // animation is part of the lifecycle, not decoration.
      setRunOutcome('completed')
      await new Promise(resolve => setTimeout(resolve, 2400))
      setRunOutcome(null)
    } catch (e: any) {
      toast(e.message, 'err')
      // Only a failed POST should remove the optimistic user message.  Once a
      // run exists, keep it visible and show the persisted task/result instead.
      if (!id) setMessages(prev => prev.filter(m => m.id !== local.id))
      else setRunError(e.message || 'The task needs attention; reload to retry.')
    } finally {
      if (id && finishedCleanly) finishRun(id)
      else if (!id) {
        busyRef.current = false
        setBusy(false); setActiveRunId(null); clearStream()
      }
      // If an existing run could not be watched or reloaded, leave its card and
      // session attachment intact.  The visible Reload action can reattach it.
    }
  }

  const stop = async () => {
    const id = runRef.current || runId
    if (!id) { busyRef.current = false; setBusy(false); setRunError(null); clearStream(); return }
    await post(`/tasks/${id}/stop`).catch(() => {})
    // Stop is acknowledged by the task state, not by hiding the card early.
    try {
      await watchRun(id, runConversationRef.current || '')
      finishRun(id)
    } catch (error) {
      setRunError(errorText(error))
      toast(errorText(error), 'err')
    }
  }
  const upload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files || [])
    if (!picked.length) return
    const uploaded: string[] = []
    for (const f of picked) {
      const fd = new FormData(); fd.append('file', f)
      try {
        const resp = await fetch('/api/files/upload', { method: 'POST', body: fd })
        const r = await resp.json()
        if (r.path) {
          uploaded.push(r.path)
          fileMeta.current[r.path] = {
            path: r.path, name: r.name || f.name, extension: r.extension || '',
            mime_type: r.mime_type || f.type, size: r.size ?? f.size,
            category: r.category || '', url: `/api/files/download?path=${encodeURIComponent(r.path)}`,
          }
          toast(`${f.name} ✓`, 'ok')
        } else toast(r.detail || (lang === 'fa' ? 'بارگذاری ناموفق' : 'Upload failed'), 'err')
      } catch (err: any) { toast(err.message, 'err') }
    }
    uploadResolve.current?.(uploaded)
    uploadResolve.current = null
    e.target.value = ''
  }
  const pickFile = () => new Promise<string[]>(resolve => {
    uploadResolve.current = resolve
    fileRef.current?.click()
  })
  const promptSources: PromptBarSource[] = [
    { key: 'files', name: lang === 'fa' ? 'فایل‌ها' : 'Files & photos',
      description: lang === 'fa' ? 'بارگذاری از دستگاه' : 'Upload from this device',
      icon: <Paperclip size={15}/>, attach: true },
    { key: 'workspace', name: lang === 'fa' ? 'فضای کار' : 'Workspace',
      description: lang === 'fa' ? 'اسناد و پرونده‌های محلی' : 'Local files and documents',
      icon: <FileText size={15}/> },
  ]
  const promptModels = [
    { key: 'auto', name: lang === 'fa' ? 'خودکار' : 'Auto', tag: 'auto' },
    ...models.map(m => ({ key: m.id, name: m.label, tag: m.default ? '★' : '' })),
  ]
  const copy = (m: Message) => {
    navigator.clipboard?.writeText(m.content)
    setCopied(m.id); setTimeout(() => setCopied(null), 1600)
    toast(tr('copied'), 'ok')
  }
  // Events for the run the card belongs to. Some pipelines stamp the streamed events with
  // their own nested run id, which never equals the id the API returned — in that case fall
  // back to the newest run's events instead of going blind (the card used to sit at
  // "thinking" for the whole turn because of exactly this).
  const currentRunEvents = useMemo(() => {
    if (!runId) return events
    const mine = events.filter(e => !e.run_id || e.run_id === runId)
    if (mine.some(e => e.run_id === runId)) return mine
    const latest = events.length ? events[events.length - 1].run_id : undefined
    return latest ? events.filter(e => !e.run_id || e.run_id === latest) : events
  }, [events, runId])
  // The globe is driven by real run events only (tool_call / tool_done / streams / task_done).
  const orb = useAgentOrb({ events: currentRunEvents, segments, streamText, reasoningText,
    busy: busy || Boolean(streamText), error: runError, outcome: runOutcome })
  const devEnv = (import.meta as unknown as { env?: { DEV?: boolean } }).env
  if (devEnv?.DEV) {
    // dev-only probe: lets the QA scripts see *why* the globe is in a given state
    ;(window as unknown as Record<string, unknown>).__orbDebug = {
      state: orb.state, reason: orb.reason, runId, busy,
      events: currentRunEvents.length, lastType: currentRunEvents[currentRunEvents.length - 1]?.type ?? null,
      myRun: runId, eventRun: currentRunEvents[currentRunEvents.length - 1]?.run_id ?? null,
      stream: streamText.length, error: runError ?? null,
    }
  }
  const orbText = lang === 'fa' ? 'ام‌ایجنت · خودکار · ' : 'M·AGENT · AUTONOMOUS · '
  const liveConversationMatches = !runId || !runConversationRef.current || activeConvId === runConversationRef.current
  const latestEvent = [...currentRunEvents].reverse().find(e => e.message && e.type !== 'stream_delta' && e.type !== 'reasoning_delta')
  const statusLabel = orbState === 'searching' ? tr('searching')
    : orbState === 'executing' ? tr('executing') : tr('thinking')

  // ---- the globe under the answer tells the story of the turn -------------------
  // Its rings distil everything the turn produces: the user's request, tool names, files,
  // URLs, numbers, reasoning headlines, answer headings and status — not just step titles.
  // Updates are coalesced (useSteadyText) because every text change rebuilds the glyph field.
  const liveActive = (busy || streamText || reasoningText || segments.length > 0) && liveConversationMatches
  const livePhrases = useMemo(() => composeRichPhrases({
    segments,
    events: currentRunEvents,
    streamText,
    reasoningText,
    messages,
    status: statusLabel,
    model,
    lang,
    limit: 15,
  }), [segments, currentRunEvents, streamText, reasoningText, messages, statusLabel, model, lang])
  const liveOrbText = useSteadyText(livePhrases.slice(0, 5).join(' · ') || orbText)
  const liveRings = useSteadyText(livePhrases.join('|'))
  return <div className="flex h-full min-h-0">
    <div className="flex-1 flex flex-col min-w-0 min-h-0">
      {/* Messages */}
      <div ref={scrollRef} onScroll={onScroll} data-testid="chat-scroll" className="flex-1 min-h-0 overflow-y-auto px-3 md:px-8 py-5 md:py-7">
        <div ref={contentRef} className="max-w-3xl mx-auto space-y-5">
          {!messages.length && <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }}
            transition={{ type: 'spring', stiffness: 220, damping: 22 }}
            className="py-6 md:py-12 flex flex-col items-center gap-5 text-center">
            {/* the orbital globe is the front door: four times the old 92 px. The row
                density, type size and rim taper are tuned against the reference globe —
                letters that fill their row, a near-uniform type size, and no fringe. */}
            <MOrbitalCore
              className="w-[min(368px,66vw)] h-[min(368px,66vw)] shrink-0"
              text="MAMAD.IEZAD.AGENT.XYZ.MMDVERSE.GODDEV "
              fontFamily="'Gravebloom', system-ui, sans-serif"
              colors={dark ? ['#FFFFFF', '#7C5CFF'] : ['#1B2140', '#8C89C8']}
              state={orb.state}
              pulseSignal={orb.pulseSignal}
              pulseLatitude={orb.pulseLatitude}
              bands={11}
              glyphScale={0.31}
              spacing={0.82}
              letterSpacing={0.10}
              lineHeight={0.5}
              perspective={0.3}
              rim={0.35}
              highlight={0}
              backOpacity={0.20}
              tilt={55}
              uppercase
              size={0.92}
              spin={0.035}
              flow={-0.20}
              pulseStrength={0.9}
            />
            <div className="space-y-2">
              <h1 className="text-2xl md:text-4xl display gradient-text">
                {lang === 'fa' ? 'فضای کاری مستقل شما' : 'Your autonomous workspace'}
              </h1>
              <p className="text-sm muted max-w-md leading-relaxed">
                {lang === 'fa'
                  ? 'برنامه‌ریزی، جستجو، اجرای دستور، ساخت فایل و هماهنگی عامل‌ها — همه محلی روی دستگاه شما.'
                  : 'Plan, search, execute, generate files and coordinate agents — all locally on your device.'}
              </p>
            </div>
            {!providers.length && <Card className="px-4 py-3 text-xs muted max-w-md">
              <span className="flex items-center gap-2 justify-center"><Sparkles size={14} className="accent-text"/>{tr('noProviders')}</span>
            </Card>}
          </motion.div>}

          {messages.map((m, idx) => <motion.div key={m.id}
            initial={{ opacity: 0, y: 14, scale: .985 }} animate={{ opacity: 1, y: 0, scale: 1 }}
            transition={{ type: 'spring', stiffness: 320, damping: 26, delay: idx === messages.length - 1 ? .03 : 0 }}
            className={`flex items-end gap-2 ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            {m.role !== 'user' && <div className="hidden sm:flex w-8 h-8 rounded-full shrink-0 items-center justify-center mb-1"
              style={{ background: 'linear-gradient(145deg, #C9D0DA 0%, #7F8998 45%, #3E4551 100%)' }}>
              <Sparkles size={13} className="text-white"/>
            </div>}
            <div className={`max-w-[94%] sm:max-w-[85%] rounded-2xl px-4 py-3 shadow-lift ${
              m.role === 'user'
                ? 'text-white bg-gradient-to-br from-[#3B424F] to-[#252A33] rounded-ee-md'
                : 'surface-2 rounded-es-md'}`}>
              {m.role === 'user' && <AttachmentStrip files={normalizeAttachments(m.metadata)} dark={dark}/>}
              {m.role === 'user'
                ? <div className="text-sm whitespace-pre-wrap break-words leading-relaxed">{m.content}</div>
                : <>
                    {m.metadata?.reasoning && <div className="mb-3">
                      <button onClick={() => setShowReason(v => !v)}
                        className="flex items-center gap-1.5 text-[11px] accent-text hover:opacity-80">
                        <Brain size={12}/>{tr('reasoning')}<ChevronDown size={12} className={`transition ${showReason ? 'rotate-180' : ''}`}/>
                      </button>
                      <AnimatePresence>{showReason && <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }}
                        className="overflow-hidden thinking-surface rounded-xl mt-2">
                        <div className="px-3 py-2 text-[11px] leading-relaxed muted whitespace-pre-wrap max-h-44 overflow-y-auto">{m.metadata.reasoning}</div>
                      </motion.div>}</AnimatePresence>
                    </div>}
                    <MessageTrace message={m}/>
                    {m.content ? <Markdown content={m.content}/>
                      : <div className="text-xs muted flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full pulse-dot" style={{ background: 'var(--err)' }}/>
                        {lang === 'fa' ? 'پاسخی ثبت نشد' : 'No response recorded'}</div>}
                    {m.metadata?.scope_notes?.length > 0 && <div data-testid="scope-notes"
                      className="mt-2 pt-2 border-t text-[11px] muted font-mono whitespace-pre-wrap">
                       {(m.metadata?.scope_notes || []).join('\n')}
                    </div>}
                  </>}
              {m.metadata?.artifacts?.length > 0 && <div className="mt-3 flex flex-wrap gap-1.5">
                {(m.metadata?.artifacts || []).map((a: string) => <a key={a} href={`/api/files/download?path=${encodeURIComponent(a)}`}
                  className="surface rounded-lg px-2 py-1 text-[11px] flex items-center gap-1 hover:border-copper/50 transition max-w-full truncate">
                  <Paperclip size={11}/>{a.split('/').pop()}</a>)}
              </div>}
              <div className="mt-2.5 flex items-center gap-2 text-[10px] opacity-65 flex-wrap">
                {m.metadata?.cancelled && <span className="flex items-center gap-1 accent-text">
                  <OctagonX size={10}/>{lang === 'fa' ? 'توقف داده شد — همین‌جا حفظ شد' : 'stopped — kept as-is'}</span>}
                <span>{new Date(m.created_at).toLocaleTimeString(lang === 'fa' ? 'fa-IR' : 'en-US', { hour: '2-digit', minute: '2-digit' })}</span>
                {m.model_id && <span className="truncate max-w-[100px]">· {m.model_id.slice(0, 14)}</span>}
                {m.run_id && <button onClick={() => setTimeline({ id: m.run_id, status: 'inspect' })}
                  className="flex items-center gap-1 hover:opacity-100 hover:accent-text transition"><Clock size={10}/> {tr('runDetails')}</button>}
                <button onClick={() => copy(m)} className="ms-auto hover:opacity-100 flex items-center gap-1">
                  {copied === m.id ? <Check size={11}/> : <Copy size={11}/>}</button>
              </div>
            </div>
          </motion.div>)}

          {/* Live streaming response: real reasoning + real answer deltas */}
          <AnimatePresence>{liveActive && <motion.div data-testid="live-answer-card"
            initial={{ opacity: 0, y: 16, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1, transition: { duration: 0.42, ease: [0.22, 1, 0.36, 1] } }}
            exit={{ opacity: 0, y: -6, transition: { duration: 0.28 } }}
            className="flex flex-col gap-1.5">
            <SwarmCursor
              count={swarmCount}
              size={2.1}
              color={dark ? '#9FB3D9' : '#2852f5'}
              accentColor={dark ? '#7EC9FF' : '#2852f5'}
              spread={68}
              swirl={0.55}
              idle="card"
              targets=""
              clickEffect="pulse"
              intro={false}
              lightMode={!dark}
              className="!w-full rounded-2xl"
            >
              <div className="w-full px-4 py-3">
                {runError && <div role="alert" className="mb-2 rounded-lg border border-[var(--err)] px-3 py-2 text-xs text-[var(--err)] break-words">
                  <div>{runError}</div>
                  <button type="button" className="mt-1 underline opacity-90 hover:opacity-100"
                    onClick={() => window.location.reload()}>
                    {lang === 'fa' ? 'بارگیری مجدد' : 'Reload'}
                  </button>
                </div>}
                <div className="flex items-center gap-2 mb-2">
                  <span className="text-[11px] font-medium accent-text flex items-center gap-1.5">
                    <Zap size={12}/>{statusLabel}</span>
                  {elapsed > 0 && <span className="text-[10px] muted">{elapsed}s</span>}
                </div>
                <SegmentTrace segments={segments} live className="mb-3"/>
                {reasoningText && <div className="thinking-surface rounded-xl mb-3 overflow-hidden">
                  <div className="px-3 py-1.5 flex items-center gap-1.5 text-[10px] font-medium accent-text border-b hairline"
                    style={{ borderColor: 'color-mix(in srgb, var(--accent) 20%, transparent)' }}>
                    <Brain size={11}/>{tr('reasoning')}
                  </div>
                  <div className="px-3 py-2 text-[11px] leading-relaxed muted whitespace-pre-wrap max-h-48 overflow-y-auto break-words">
                    {reasoningText}<span className="stream-caret" style={{ width: 5, height: '.9em' }}/>
                  </div>
                </div>}
                {streamText
                  ? <div className="prose-agent text-sm"><StreamingMarkdown content={streamText}/><span className="stream-caret"/></div>
                  : <div className="text-xs muted flex items-center gap-2">
                      <span className="w-1.5 h-1.5 rounded-full pulse-dot" style={{ background: 'var(--accent)' }}/>
                      <span className="truncate">{latestEvent?.message?.slice(0, 110) || `${tr('thinking')}…`}</span>
                    </div>}
              </div>
            </SwarmCursor>
            {/* The globe lives under the card, rides down with it while the turn runs, and
                is born / dies like a small bang: a point that inflates, then collapses. */}
            <motion.div
              data-testid="live-orb"
              ref={liveOrbRef}
              className="flex justify-center pt-1 origin-center"
              initial={{ scale: 0.48, opacity: 0, y: 20, rotate: -6 }}
              animate={{
                scale: 1,
                opacity: 1,
                y: 0,
                rotate: 0,
                transition: {
                  scale: { type: 'spring', stiffness: 115, damping: 14, mass: 0.9, delay: 0.1 },
                  opacity: { duration: 0.65, ease: [0.22, 1, 0.36, 1], delay: 0.1 },
                  y: { duration: 0.7, ease: [0.22, 1, 0.36, 1], delay: 0.1 },
                  rotate: { duration: 0.8, ease: 'easeOut', delay: 0.1 },
                },
              }}
              exit={{
                scale: 0.55,
                opacity: 0,
                y: -8,
                transition: { duration: 0.34, ease: 'easeIn' },
              }}
            >
              <MOrbitalCore
                className="w-[min(184px,46vw)] h-[min(184px,46vw)]"
                text={liveOrbText}
                fontFamily="'Black Manta Brush', system-ui, sans-serif"
                ringText={liveRings ? liveRings.split('|').filter(Boolean) : undefined}
                colors={dark ? ['#FFFFFF', '#7C5CFF'] : ['#1B2140', '#8C89C8']}
                state={orb.state}
                pulseSignal={orb.pulseSignal}
                pulseLatitude={orb.pulseLatitude}
                bands={9}
                glyphScale={0.26}
                spacing={0.85}
                letterSpacing={0.10}
                lineHeight={0.5}
                perspective={0.3}
                rim={0.35}
                highlight={0}
                backOpacity={0.20}
                tilt={55}
                uppercase
                spin={0.0315}
                flow={-0.20}
                size={0.92}
                pulseStrength={0.85}
                ariaLabel={statusLabel}
              />
            </motion.div>
          </motion.div>}</AnimatePresence>
          <div ref={endRef}/>
        </div>
      </div>

      {/* Height-zero wrapper: the chip floats fully ABOVE the composer (no layout shift,
          and it can never peek out from behind the bar as a stray bump). */}
      {!atBottom && <div className="relative h-0 z-30 flex justify-center pointer-events-none">
        <button onClick={() => { setAtBottom(true); scrollToBottom() }}
          className="pointer-events-auto absolute bottom-full mb-1.5 left-1/2 -translate-x-1/2 surface-2 rounded-full px-3 py-1.5 text-xs shadow-luxury flex items-center gap-1.5 accent-text">
          <ArrowDown size={13}/>{lang === 'fa' ? 'پایین' : 'Latest'}
        </button>
      </div>}

      {/* Composer — exact React Bits PromptBar */}
      <div className="px-3 md:px-8 py-2.5 md:py-3 pb-safe-nav shrink-0 z-20">
        <div className="max-w-3xl mx-auto"
          onKeyDownCapture={e => {
            // Enter always inserts a newline; sending is only via the arrow tile.
            if (e.key === 'Enter' && !e.shiftKey && (e.target as HTMLElement)?.tagName === 'TEXTAREA') {
              e.stopPropagation()
            }
          }}>
          <input ref={fileRef} type="file" className="hidden" onChange={upload}/>
          <PromptBar
            key={model}
            placeholder={tr('placeholder')}
            sources={promptSources}
            models={promptModels}
            defaultModel={model}
            efforts={[]}
            width={720}
            radius={20}
            maxRows={5}
            background={dark ? '#191C22' : '#F5F6F8'}
            color={dark ? '#ECEEF2' : '#1B1E24'}
            menuBackground={dark ? '#191C22' : '#F5F6F8'}
            sparkColor={dark ? '#B7C1CF' : '#4B525E'}
            busy={busy}
            onSend={(content, detail) => {
              if (detail.model?.key) setModel(detail.model.key)
              send(content, detail.attachments)
            }}
            onStop={stop}
            onAttach={pickFile}
            className="mx-auto"
          />
          <div className="hidden sm:flex items-center justify-between text-[10px] muted mt-1.5 px-1">
            <span>m-agent · localhost · {tr('autonomy')}</span>
            <span>{lang === 'fa' ? 'Enter = خط جدید · ارسال با فلش' : 'Enter = newline · Send with arrow'}</span>
          </div>
        </div>
      </div>
    </div>

    {/* Desktop live activity rail */}
    <aside className="hidden xl:block w-72 shrink-0 border-s hairline p-4 overflow-y-auto">
      <ApprovalPanel runId={runId ?? undefined}/>
      <ActivityPanel events={currentRunEvents}/>
    </aside>

    {/* On-demand activity / timeline sheets */}
    <Modal open={showActivity} onClose={() => setShowActivity(false)} title={tr('activity')}>
      <ApprovalPanel runId={runId ?? undefined}/>
      <ActivityPanel events={currentRunEvents}/>
    </Modal>

    <Modal open={!!timeline} onClose={() => setTimeline(null)} title={tr('timeline')} wide>
      {timeline && <TaskTimeline task={timeline} onClose={() => setTimeline(null)}/>}
    </Modal>

  </div>
}
