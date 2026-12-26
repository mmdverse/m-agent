import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Copy, Clock, Sparkles, Check, Paperclip,
  ChevronDown, ArrowDown, Brain, Zap, Search, FileText, ShieldCheck, X } from 'lucide-react'
import { get, post } from '../services/api'
import { useApp, useLive } from '../stores/AppContext'
import { Card, Modal } from '../components/UI'
import { Markdown } from '../components/Markdown'
import { Orb } from '../animations/Orb'
import PromptBar, { type PromptBarSource } from '../micro/PromptBar'
import { useVoiceOrb } from '../micro/useVoiceOrb'
import SwarmCursor from '../reactbits/SwarmCursor'
import { ActivityPanel, TaskTimeline } from '../components/Timeline'
import type { Message } from '../types'

const suggestions = [
  { fa: 'وضعیت سیستم را بررسی کن', en: 'Check system health', icon: ShieldCheck },
  { fa: 'آخرین اخبار هوش مصنوعی را جستجو کن', en: 'Search latest AI news', icon: Search },
  { fa: 'یک سند DOCX بساز', en: 'Generate a DOCX report', icon: FileText },
]

export const ChatPage: React.FC = () => {
  const { tr, lang, theme, clearStream, orbState, setActiveRunId, waitTaskDone, toast,
    activeConvId, setActiveConvId, messages, setMessages, providers, model, setModel,
    showActivity, setShowActivity, refreshConversations } = useApp()
  const dark = theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  const { events, streamText, reasoningText } = useLive()
  const [busy, setBusy] = useState(false)
  const [runId, setRunId] = useState<string | null>(null)
  const [startedAt, setStartedAt] = useState<number>(0)
  const [elapsed, setElapsed] = useState(0)
  const [timeline, setTimeline] = useState<any>(null)
  const [showReason, setShowReason] = useState(true)
  const [atBottom, setAtBottom] = useState(true)
  const [copied, setCopied] = useState<string | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const uploadResolve = useRef<((files: string[]) => void) | null>(null)
  const busyRef = useRef(false)
  const voice = useVoiceOrb()
  const voiceOnRef = useRef(false)
  const [voiceOpen, setVoiceOpen] = useState(false)
  const [voiceTranscript, setVoiceTranscript] = useState('')
  const voiceSpoke = useRef(false)
  const voiceOpenRef = useRef(false)
  voiceOpenRef.current = voiceOpen
  const lastVoiceError = useRef<string | null>(null)

  useEffect(() => {
    if (voice.error && voice.error !== lastVoiceError.current) {
      lastVoiceError.current = voice.error
      if (!voiceOpenRef.current) toast(voice.error, 'err')
    } else if (!voice.error) lastVoiceError.current = null
  }, [voice.error, toast])

  useEffect(() => {
    if (voice.phase === 'speaking') { voiceSpoke.current = true; return }
    if (!voiceSpoke.current || voice.phase) return
    voiceSpoke.current = false
    const t = setTimeout(() => setVoiceOpen(false), 700)
    return () => clearTimeout(t)
  }, [voice.phase])


  // Instant scroll in rAF: smooth scroll restarted per delta is a major source of chat stutter.
  const scrollToBottom = useCallback(() => {
    requestAnimationFrame(() => endRef.current?.scrollIntoView({ behavior: 'auto', block: 'end' }))
  }, [])
  const onScroll = () => {
    const el = scrollRef.current
    if (!el) return
    setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 120)
  }
  useEffect(() => { if (atBottom) scrollToBottom() }, [messages.length, busy, streamText, reasoningText, atBottom, scrollToBottom])
  useEffect(() => {
    if (!busy) return
    const id = window.setInterval(() => setElapsed(Math.floor((Date.now() - startedAt) / 1000)), 500)
    return () => clearInterval(id)
  }, [busy, startedAt])


  const models = providers.flatMap(p => (p.models || []).filter((m: any) => m.enabled).map((m: any) => ({
    id: m.id, label: `${p.name} · ${m.display_name}`, default: m.is_default })))

  const send = async (override?: string, files?: string[]) => {
    const content = (override ?? '').trim()
    const attachments = files ?? []
    if ((!content && !attachments.length) || busyRef.current) return
    busyRef.current = true
    setBusy(true); setStartedAt(Date.now()); setElapsed(0); setAtBottom(true)
    clearStream()
    const local: Message = { id: 'tmp-' + Date.now(), role: 'user', content, created_at: new Date().toISOString() }
    setMessages(prev => [...prev, local])
    try {
      const res = await post('/conversations/chat', {
        message: content, conversation_id: activeConvId, model_id: model === 'auto' ? null : model,
        auto_model: model === 'auto', attachments, stream: true,
      })
      setRunId(res.run_id); setActiveRunId(res.run_id)
      // Resolve immediately on the WS task_done event; poll is only a safety net.
      let finished = false
      const wsDone = waitTaskDone(res.run_id).then(s => { finished = true; return s })
      const poll = (async () => {
        for (let i = 0; i < 180 && !finished; i++) {
          await new Promise(r => setTimeout(r, 1500))
          if (finished) break
          const t = await get(`/tasks/${res.run_id}`).catch(() => null)
          if (t && ['completed', 'failed', 'cancelled'].includes(t.status)) {
            finished = true
            if (t.error) toast(t.error.slice(0, 180), 'err')
            break
          }
        }
        return null
      })()
      await Promise.race([wsDone, poll])
      const c = await get(`/conversations/${res.conversation_id}`)
      setActiveConvId(res.conversation_id)
      setMessages(c.messages || [])
      if (voiceOnRef.current) {
        const reply = [...(c.messages || [])].reverse().find((m: any) => m.role === 'assistant')
        if (reply?.content) voice.speak(reply.content)
      }
      refreshConversations().catch(() => {})
    } catch (e: any) {
      toast(e.message, 'err')
      setMessages(prev => prev.filter(m => m.id !== local.id))
    } finally {
      busyRef.current = false
      setBusy(false); setActiveRunId(null); clearStream()
    }
  }

  // Chat-box mic button: local magent-voice VAD + STT (no cloud Web Speech API),
  // then send transcript through m-agent's normal chat pipeline and speak the reply locally.
  const onVoiceDictate = useCallback(async () => {
    setVoiceOpen(true)
    setVoiceTranscript('')
    if (!voice.connected) {
      toast(lang === 'fa'
        ? 'موتور صوتی محلی در دسترس نیست: ./scripts/start.sh را اجرا کنید یا magent-voice/voice-service.log را ببینید'
        : 'Local voice engine unreachable: run ./scripts/start.sh or check magent-voice/voice-service.log', 'err')
      return ''
    }
    voice.stop()
    const text = await voice.dictate()
    if (text) {
      setVoiceTranscript(text)
      voiceOnRef.current = true
      send(text)
    } else {
      // Nothing captured (no speech / mic unavailable): show status briefly, then close.
      setTimeout(() => setVoiceOpen(o => (voice.dictating || voice.speaking ? o : false)), 1800)
    }
    return '' // send() already added the transcript to chat; avoid duplicate draft text
  }, [voice, lang, toast, send])

  const stop = async () => {
    voice.stop()
    if (runId) await post(`/tasks/${runId}/stop`).catch(() => {})
    setBusy(false); clearStream()
  }
  const upload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]; if (!f) return
    const fd = new FormData(); fd.append('file', f)
    let uploaded: string[] = []
    try {
      const r = await fetch('/api/files/upload', { method: 'POST', body: fd }).then(r => r.json())
      if (r.path) { uploaded = [r.path]; toast(`${f.name} ✓`, 'ok') }
      else toast(r.detail || (lang === 'fa' ? 'بارگذاری ناموفق' : 'Upload failed'), 'err')
    } catch (err: any) { toast(err.message, 'err') }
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
  const currentRunEvents = useMemo(
    () => events.filter(e => !runId || e.run_id === runId || !e.run_id), [events, runId])
  const latestEvent = [...currentRunEvents].reverse().find(e => e.message && e.type !== 'stream_delta' && e.type !== 'reasoning_delta')
  const statusLabel = orbState === 'searching' ? tr('searching')
    : orbState === 'executing' ? tr('executing') : tr('thinking')
  return <div className="flex h-full min-h-0">
    <div className="flex-1 flex flex-col min-w-0 min-h-0">
      {/* Messages */}
      <div ref={scrollRef} onScroll={onScroll} className="flex-1 min-h-0 overflow-y-auto px-3 md:px-8 py-5 md:py-7">
        <div className="max-w-3xl mx-auto space-y-5">
          {!messages.length && <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }}
            transition={{ type: 'spring', stiffness: 220, damping: 22 }}
            className="py-6 md:py-12 flex flex-col items-center gap-5 text-center">
            <Orb size={92}/>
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
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 w-full max-w-2xl pt-2">
              {suggestions.map((s, i) => {
                const Icon = s.icon
                return <motion.button key={i} whileHover={{ y: -2 }} whileTap={{ scale: .98 }}
                  initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: .08 * i }}
                  onClick={() => send(lang === 'fa' ? s.fa : s.en)}
                  className="surface-2 card-lift rounded-2xl p-3 text-start flex items-center gap-2.5 text-xs">
                  <span className="w-8 h-8 rounded-xl bg-copper-soft dark:bg-copper/15 flex items-center justify-center accent-text shrink-0"><Icon size={15}/></span>
                  <span className="min-w-0 leading-snug">{lang === 'fa' ? s.fa : s.en}</span>
                </motion.button>
              })}
            </div>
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
                    {m.content ? <Markdown content={m.content}/>
                      : <div className="text-xs muted flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full pulse-dot" style={{ background: 'var(--err)' }}/>
                        {lang === 'fa' ? 'پاسخی ثبت نشد' : 'No response recorded'}</div>}
                  </>}
              {m.metadata?.artifacts?.length > 0 && <div className="mt-3 flex flex-wrap gap-1.5">
                {(m.metadata?.artifacts || []).map((a: string) => <a key={a} href={`/api/files/download?path=${encodeURIComponent(a)}`}
                  className="surface rounded-lg px-2 py-1 text-[11px] flex items-center gap-1 hover:border-copper/50 transition max-w-full truncate">
                  <Paperclip size={11}/>{a.split('/').pop()}</a>)}
              </div>}
              <div className="mt-2.5 flex items-center gap-2 text-[10px] opacity-65 flex-wrap">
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
          <AnimatePresence>{(busy || streamText || reasoningText) && <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
            className="flex items-start gap-2.5">
            <Orb size={40} showLabel={false} chat streaming={Boolean(streamText)}/>
            <SwarmCursor
              count={160}
              size={2.1}
              color={dark ? '#9FB3D9' : '#2852f5'}
              accentColor={dark ? '#7EC9FF' : '#2852f5'}
              spread={68}
              swirl={0.55}
              idle="gather"
              targets=""
              clickEffect="pulse"
              intro={false}
              lightMode={!dark}
              className="!w-full rounded-2xl"
            >
              <div className="w-full px-4 py-3">
                <div className="flex items-center gap-2 mb-2">
                  <span className="text-[11px] font-medium accent-text flex items-center gap-1.5">
                    <Zap size={12}/>{statusLabel}</span>
                  {elapsed > 0 && <span className="text-[10px] muted">{elapsed}s</span>}
                  <span className="ms-auto shimmer h-1 w-14 rounded-full"/>
                </div>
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
                  ? <div className="prose-agent text-sm"><Markdown content={streamText}/><span className="stream-caret"/></div>
                  : <div className="text-xs muted flex items-center gap-2">
                      <span className="w-1.5 h-1.5 rounded-full pulse-dot" style={{ background: 'var(--accent)' }}/>
                      <span className="truncate">{latestEvent?.message?.slice(0, 110) || `${tr('thinking')}…`}</span>
                    </div>}
              </div>
            </SwarmCursor>
          </motion.div>}</AnimatePresence>
          <div ref={endRef}/>
        </div>
      </div>

      {!atBottom && <div className="relative flex justify-center pointer-events-none -mb-9 z-10">
        <button onClick={() => { setAtBottom(true); scrollToBottom() }}
          className="pointer-events-auto surface-2 rounded-full px-3 py-1.5 text-xs shadow-luxury flex items-center gap-1.5 accent-text">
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
            onDictate={onVoiceDictate}
            className="mx-auto"
          />
          <div className="hidden sm:flex items-center justify-between text-[10px] muted mt-1.5 px-1">
            <span>m-agent · localhost · {voice.connected
              ? (lang === 'fa' ? 'میکروفون محلی آماده · پاسخ صوتی با Orb' : 'Local mic ready · voice reply synced to Orb')
              : tr('autonomy')}</span>
            <span>{lang === 'fa' ? 'Enter = خط جدید · ارسال با فلش' : 'Enter = newline · Send with arrow'}</span>
          </div>
        </div>
      </div>
    </div>

    {/* Desktop live activity rail */}
    <aside className="hidden xl:block w-72 shrink-0 border-s hairline p-4 overflow-y-auto">
      <ActivityPanel events={currentRunEvents}/>
    </aside>

    {/* On-demand activity / timeline sheets */}
    <Modal open={showActivity} onClose={() => setShowActivity(false)} title={tr('activity')}>
      <ActivityPanel events={currentRunEvents}/>
    </Modal>

    <Modal open={!!timeline} onClose={() => setTimeline(null)} title={tr('timeline')} wide>
      {timeline && <TaskTimeline task={timeline} onClose={() => setTimeline(null)}/>}
    </Modal>

    {/* Live local voice conversation window with SignalOrb */}
    <AnimatePresence>{voiceOpen && <motion.div
      initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/55 backdrop-blur-sm p-4"
      onClick={() => { voice.stop(); setVoiceOpen(false) }}>
      <motion.div initial={{ scale: 0.92, y: 12 }} animate={{ scale: 1, y: 0 }} exit={{ scale: 0.95, opacity: 0 }}
        className="relative w-full max-w-xs flex flex-col items-center gap-4 rounded-3xl surface-2 px-6 py-8 text-center shadow-2xl"
        onClick={e => e.stopPropagation()}>
        <button onClick={() => { voice.stop(); setVoiceOpen(false) }}
          className="absolute top-3 end-3 p-2 rounded-xl surface muted" aria-label={tr('close')}><X size={16}/></button>
        <Orb size={128} showLabel={false}/>
        <div className="space-y-1">
          <div className="text-sm font-medium">
            {voice.error ? (lang === 'fa' ? 'خطای موتور صوتی' : 'Voice engine error')
              : voice.phase === 'speaking' ? (lang === 'fa' ? 'در حال پاسخگویی…' : 'Speaking…')
              : (lang === 'fa' ? 'در حال گوش دادن…' : 'Listening…')}
          </div>
          <div className="text-xs muted leading-relaxed break-words">
            {voice.error || voiceTranscript || (lang === 'fa'
              ? 'میکروفون محلی روی دستگاه شما گوش می‌دهد'
              : 'Listening on your device’s local microphone')}
          </div>
        </div>
        <button onClick={() => { voice.stop(); setVoiceOpen(false) }}
          className="px-5 py-2 rounded-xl surface text-xs font-medium">
          {lang === 'fa' ? 'توقف' : 'Stop'}
        </button>
      </motion.div>
    </motion.div>}</AnimatePresence>
  </div>
}
