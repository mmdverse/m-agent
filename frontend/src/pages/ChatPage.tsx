import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Plus, Copy, Clock, Cpu, Sparkles, Check, Paperclip, X,
  History, Activity, ChevronDown, ArrowDown, Brain, Zap, Search, Terminal, FileText, ShieldCheck } from 'lucide-react'
import { get, post, del } from '../services/api'
import { useApp, useLive } from '../stores/AppContext'
import { Btn, Card, Modal, Empty } from '../components/UI'
import { Markdown } from '../components/Markdown'
import { Orb } from '../animations/Orb'
import PromptBar, { type PromptBarSource } from '../micro/PromptBar'
import PixelCard from '../components/PixelCard'
import { ActivityPanel, TaskTimeline } from '../components/Timeline'
import type { Conversation, Message, Provider } from '../types'

const suggestions = [
  { fa: 'وضعیت سیستم را بررسی کن', en: 'Check system health', icon: ShieldCheck },
  { fa: 'آخرین اخبار هوش مصنوعی را جستجو کن', en: 'Search latest AI news', icon: Search },
  { fa: 'یک سند DOCX بساز', en: 'Generate a DOCX report', icon: FileText },
]

export const ChatPage: React.FC = () => {
  const { tr, lang, theme, clearStream, orbState, setActiveRunId, waitTaskDone, toast } = useApp()
  const dark = theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  const { events, streamText, reasoningText } = useLive()
  const [convs, setConvs] = useState<Conversation[]>([])
  const [active, setActive] = useState<Conversation | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const [model, setModel] = useState('auto')
  const [busy, setBusy] = useState(false)
  const [runId, setRunId] = useState<string | null>(null)
  const [startedAt, setStartedAt] = useState<number>(0)
  const [elapsed, setElapsed] = useState(0)
  const [timeline, setTimeline] = useState<any>(null)
  const [showHistory, setShowHistory] = useState(false)
  const [showActivity, setShowActivity] = useState(false)
  const [showReason, setShowReason] = useState(true)
  const [atBottom, setAtBottom] = useState(true)
  const [copied, setCopied] = useState<string | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const uploadResolve = useRef<((files: string[]) => void) | null>(null)
  const busyRef = useRef(false)

  const load = useCallback(async () => {
    const [c, p] = await Promise.all([get('/conversations'), get('/providers')])
    setConvs(c.conversations || [])
    setProviders(p.providers || [])
  }, [])
  useEffect(() => { load().catch(e => toast(e.message, 'err')) }, [load])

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

  const openConv = async (id: string) => {
    const c = await get(`/conversations/${id}`)
    setActive(c); setMessages(c.messages || []); setShowHistory(false)
  }
  const newChat = () => {
    setActive(null); setMessages([]); setShowHistory(false)
    setRunId(null); setActiveRunId(null); clearStream(); setTimeline(null)
  }

  const models = providers.flatMap(p => p.models.filter(m => m.enabled).map(m => ({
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
        message: content, conversation_id: active?.id, model_id: model === 'auto' ? null : model,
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
      await openConv(res.conversation_id)
      get('/conversations').then(c => setConvs(c.conversations || [])).catch(() => {})
    } catch (e: any) {
      toast(e.message, 'err')
      setMessages(prev => prev.filter(m => m.id !== local.id))
    } finally {
      busyRef.current = false
      setBusy(false); setActiveRunId(null); clearStream()
    }
  }

  const stop = async () => { if (runId) await post(`/tasks/${runId}/stop`).catch(() => {}); setBusy(false); clearStream() }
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
  const timeStr = new Date().toLocaleTimeString(lang === 'fa' ? 'fa-IR' : 'en-US', { hour: '2-digit', minute: '2-digit' })

  return <div className="flex h-full min-h-0">
    {/* Conversation history rail (desktop) */}
    <aside className="hidden lg:flex w-64 shrink-0 flex-col border-e hairline">
      <div className="p-3"><Btn variant="primary" className="w-full shadow-warm" onClick={newChat}><Plus size={16}/>{tr('newChat')}</Btn></div>
      <div className="flex-1 overflow-y-auto px-2 space-y-1 no-scrollbar">
        {convs.map(c => <button key={c.id} onClick={() => openConv(c.id)}
          className={`w-full text-start px-3 py-2.5 rounded-xl text-sm truncate transition ${
            active?.id === c.id ? 'surface-2 font-medium border-s-[3px]' : 'hover:bg-copper-soft/40 dark:hover:bg-copper/10 muted'}`}
          style={active?.id === c.id ? { borderInlineStartColor: 'var(--accent)' } : undefined}>
          {c.title}
        </button>)}
        {!convs.length && <div className="text-xs muted px-3 py-6 text-center">{lang === 'fa' ? 'تاریخچه‌ای نیست' : 'No history yet'}</div>}
      </div>
    </aside>

    <div className="flex-1 flex flex-col min-w-0 min-h-0">
      {/* Header */}
      <header className="flex items-center gap-2 px-3 md:px-6 py-2.5 border-b hairline glass shrink-0 z-20">
        <Btn variant="ghost" size="sm" className="lg:hidden shrink-0" onClick={() => setShowHistory(true)} aria-label={tr('chat')}><History size={17}/></Btn>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium truncate">{active?.title || (lang === 'fa' ? 'گفتگوی جدید' : 'New conversation')}</div>
          <div className="text-[10px] tracking-lux muted flex items-center gap-1.5">
            <span className="w-1.5 h-1.5 rounded-full pulse-dot" style={{ background: 'var(--ok)' }}/>{tr('autonomy')}
          </div>
        </div>
        <div className="relative shrink-0">
          <Cpu size={13} className="pointer-events-none absolute top-1/2 -translate-y-1/2 start-2.5 muted"/>
          <select value={model} onChange={e => setModel(e.target.value)} aria-label={tr('autoModel')}
            className="surface rounded-xl text-xs py-2 ps-7 pe-2 outline-none max-w-[38vw] md:max-w-xs focus:border-copper transition">
            <option value="auto">{lang === 'fa' ? 'خودکار' : 'Auto'}</option>
            {models.map(m => <option key={m.id} value={m.id}>{m.label}{m.default ? ' ★' : ''}</option>)}
          </select>
        </div>
        <Btn variant="ghost" size="sm" onClick={() => setShowActivity(true)} title={tr('activity')} className="hidden sm:inline-flex shrink-0 relative">
          <Activity size={17}/>
          {currentRunEvents.length > 0 && <span className="absolute top-0 end-0 w-2 h-2 rounded-full" style={{ background: 'var(--accent)' }}/>}
        </Btn>
        <Btn variant="ghost" size="sm" onClick={newChat} title={tr('newChat')} className="shrink-0"><Plus size={17}/></Btn>
      </header>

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
            <Orb size={40} showLabel={false}/>
            <PixelCard
              trigger="always"
              variant="default"
              colors={dark ? ['#ECEEF2', '#B7C1CF', '#7D8796'] : ['#2A2F38', '#4B525E', '#8A93A1']}
              glowColor={dark ? '#AAB4C2' : '#646D7B'}
              gap={6}
              pixelSize={2}
              speed={30}
              opacity={0.35}
              fade={0.7}
              spotlight={0.5}
              glow={0.45}
              intro={false}
              clickPulse={false}
              theme={dark ? 'dark' : 'light'}
              radius={18}
              className="!w-full !h-auto text-start"
              style={{ width: '100%', height: 'auto' }}>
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
            </PixelCard>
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
      <div className="border-t hairline glass px-3 md:px-8 py-2.5 md:py-3 pb-safe-nav shrink-0 z-20">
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
      <ActivityPanel events={currentRunEvents}/>
    </aside>

    {/* On-demand history / activity / timeline sheets */}
    <Modal open={showHistory} onClose={() => setShowHistory(false)} title={tr('chat')}>
      <div className="space-y-2">
        <Btn variant="primary" className="w-full mb-2" onClick={newChat}><Plus size={16}/>{tr('newChat')}</Btn>
        {convs.map(c => <div key={c.id} className="flex items-center gap-2 surface rounded-xl px-3 py-2">
          <button onClick={() => openConv(c.id)} className="flex-1 min-w-0 text-start truncate text-sm">{c.title}</button>
          <button onClick={async () => { await del(`/conversations/${c.id}`); load() }} className="muted hover:text-rose p-1" aria-label="delete"><X size={14}/></button>
        </div>)}
        {!convs.length && <Empty title={lang === 'fa' ? 'تاریخچه‌ای نیست' : 'No history yet'}/>}
      </div>
    </Modal>

    <Modal open={showActivity} onClose={() => setShowActivity(false)} title={tr('activity')}>
      <ActivityPanel events={currentRunEvents}/>
    </Modal>

    <Modal open={!!timeline} onClose={() => setTimeline(null)} title={tr('timeline')} wide>
      {timeline && <TaskTimeline task={timeline} onClose={() => setTimeline(null)}/>}
    </Modal>
  </div>
}
