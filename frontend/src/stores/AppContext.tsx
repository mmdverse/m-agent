import React, { createContext, useContext, useEffect, useMemo, useRef, useState, useCallback } from 'react'
import type { Event, Lang, Message, ThemeMode, Segment } from '../types'
import { get, post, put, del } from '../services/api'
import { t as translate } from '../services/i18n'

interface Toast { id: number; text: string; kind: 'ok'|'err'|'info' }
type OrbState = 'idle'|'thinking'|'searching'|'executing'|'completed'|'error'
interface Ctx {
  theme: ThemeMode; setTheme: (v: ThemeMode) => void
  lang: Lang; setLang: (v: Lang) => void
  tr: (k: string) => string
  settings: Record<string, any>; reloadSettings: () => void
  conversations: any[]; activeConvId: string | null
  messages: Message[]; setMessages: React.Dispatch<React.SetStateAction<Message[]>>
  setActiveConvId: (id: string | null) => void
  refreshConversations: () => Promise<void>
  openConversation: (id: string) => Promise<void>
  deleteConversation: (id: string) => Promise<void>
  newConversation: () => void
  providers: any[]; model: string; setModel: (m: string) => void
  showActivity: boolean; setShowActivity: (v: boolean) => void
  orbState: OrbState
  activeRunId: string | null; setActiveRunId: (id: string | null) => void
  waitTaskDone: (runId: string, timeoutMs?: number) => Promise<string | null>
  clearStream: () => void
  toast: (text: string, kind?: 'ok'|'err'|'info') => void
  toasts: Toast[]
}
/** Fast-changing stream/event state lives in its own context so token deltas never re-render the whole app. */
interface LiveCtx {
  events: Event[]; streamText: string; reasoningText: string; segments: Segment[]
}
/** Merge streamed segment frames into a sequenced list; later frames win. */
const mergeSegments = (prev: Segment[], incoming: Segment[]): Segment[] => {
  if (!incoming.length) return prev
  const map = new Map(prev.map(x => [x.segment_id, x]))
  for (const seg of incoming) {
    const old = map.get(seg.segment_id)
    map.set(seg.segment_id, old ? { ...old, ...seg } : seg)
  }
  return [...map.values()].sort((a, b) => a.seq - b.seq).slice(-160)
}
const AppCtx = createContext<Ctx | null>(null)
const LiveCtx = createContext<LiveCtx | null>(null)

function detectSystem(): 'dark'|'light' {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

const STREAM_BATCH_MS = 40 // ~25 UI updates/s max — visually instant, avoids Markdown parse storms

export const AppProvider: React.FC<{children: React.ReactNode}> = ({ children }) => {
  const [theme, setThemeState] = useState<ThemeMode>(() => (localStorage.getItem('magent.theme') as ThemeMode) || 'dark')
  const [lang, setLangState] = useState<Lang>(() => (localStorage.getItem('magent.lang') as Lang) || 'en')
  const [settings, setSettings] = useState<Record<string, any>>({})
  const [conversations, setConversations] = useState<any[]>([])
  const [activeConvId, setActiveConvId] = useState<string | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [providers, setProviders] = useState<any[]>([])
  const [model, setModel] = useState('auto')
  const [showActivity, setShowActivity] = useState(false)
  const [orbState, setOrbState] = useState<OrbState>('idle')
  const [activeRunId, setActiveRunIdState] = useState<string | null>(null)
  const [toasts, setToasts] = useState<Toast[]>([])

  // Live state (isolated context)
  const [events, setEvents] = useState<Event[]>([])
  const [streamText, setStreamText] = useState('')
  const [reasoningText, setReasoningText] = useState('')
  const [segments, setSegments] = useState<Segment[]>([])

  const activeRunIdRef = useRef<string | null>(null)
  const setActiveRunId = useCallback((id: string | null) => {
    // Update the ref synchronously so a fast WebSocket event cannot be mistaken
    // for a background run before React has rendered the new state.
    activeRunIdRef.current = id
    setActiveRunIdState(id)
  }, [])
  const orbStateRef = useRef(orbState)
  const doneWaiters = useRef(new Map<string, (status: string) => void>())
  const buffer = useRef({ stream: '', reason: '', events: [] as Event[], segs: [] as Segment[] })

  const setOrb = useCallback((next: OrbState) => {
    if (orbStateRef.current === next) return
    orbStateRef.current = next
    setOrbState(next)
  }, [])
  const pushOrb = useCallback((next: OrbState) => {
    setTimeout(() => setOrb(next), 1600)
  }, [setOrb])

  const resolved = theme === 'system' ? detectSystem() : theme
  useEffect(() => {
    document.documentElement.classList.toggle('dark', resolved === 'dark')
    document.documentElement.lang = lang
    document.documentElement.dir = lang === 'fa' ? 'rtl' : 'ltr'
    localStorage.setItem('magent.theme', theme)
    localStorage.setItem('magent.lang', lang)
  }, [resolved, lang, theme])

  const toast = useCallback((text: string, kind: 'ok'|'err'|'info' = 'info') => {
    const id = Date.now() + Math.random()
    setToasts(prev => [...prev.slice(-3), { id, text, kind }])
    setTimeout(() => setToasts(prev => prev.filter(x => x.id !== id)), 4200)
  }, [])

  const reloadSettings = useCallback(() => {
    get('/settings').then(s => {
      setSettings(s)
      if (s.theme && s.theme !== localStorage.getItem('magent.theme')) setThemeState(s.theme)
      if (s.language && s.language !== localStorage.getItem('magent.lang')) setLangState(s.language)
    }).catch(() => {})
  }, [])
  useEffect(() => { reloadSettings() }, [reloadSettings])

  const setTheme = useCallback((v: ThemeMode) => {
    setThemeState(v); put('/settings', { values: { theme: v } }).catch(() => {})
  }, [])
  const setLang = useCallback((v: Lang) => {
    setLangState(v); put('/settings', { values: { language: v } }).catch(() => {})
  }, [])
  const waitTaskDone = useCallback((runId: string, timeoutMs = 0) => new Promise<string | null>(resolve => {
    // timeoutMs = 0 means no waiter deadline (long 30+ minute tasks stay attached).
    const timer = timeoutMs > 0
      ? window.setTimeout(() => { doneWaiters.current.delete(runId); resolve(null) }, timeoutMs)
      : null
    doneWaiters.current.set(runId, status => { if (timer !== null) window.clearTimeout(timer); resolve(status) })
  }), [])

  // Live structured backend events over a single stable WebSocket.
  useEffect(() => {
    let ws: WebSocket | null = null
    let reconnect: number | undefined
    let batchTimer: number | undefined
    let batchRaf = 0
    let alive = true
    let backoff = 350
    let lastFlush = 0

    const flush = () => {
      batchRaf = 0
      lastFlush = performance.now()
      const b = buffer.current
      buffer.current = { stream: '', reason: '', events: [], segs: [] }
      if (b.stream) setStreamText(prev => (prev + b.stream).slice(-12000))
      if (b.reason) setReasoningText(prev => (prev + b.reason).slice(-8000))
      if (b.events.length) setEvents(prev => [...prev, ...b.events].slice(-200))
      if (b.segs.length) setSegments(prev => mergeSegments(prev, b.segs))
    }
    const schedule = () => {
      if (batchTimer !== undefined || batchRaf) return
      const wait = Math.max(0, STREAM_BATCH_MS - (performance.now() - lastFlush))
      batchTimer = window.setTimeout(() => {
        batchTimer = undefined
        if (!alive) return
        batchRaf = requestAnimationFrame(flush)
      }, wait)
    }
    const onDone = (status: string | undefined) => {
      // Apply any queued deltas; ChatPage owns clearing them after reload.
      if (batchTimer !== undefined) { clearTimeout(batchTimer); batchTimer = undefined }
      if (batchRaf) { cancelAnimationFrame(batchRaf); batchRaf = 0 }
      flush()
      // ChatPage clears its live card only after it has fetched the persisted
      // assistant message.  Clearing here made the card vanish before that fetch.
      setOrb(status === 'completed' ? 'completed' : 'error')
      pushOrb('idle')
    }

    const connect = () => {
      if (!alive) return
      try {
        const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
        ws = new WebSocket(`${proto}//${location.host}/ws/events`)
        ws.onopen = () => { backoff = 350 }
        ws.onmessage = m => {
          try {
            const ev: Event = JSON.parse(m.data)
            if (ev.type === 'connected') return
            const et = ev.type || ''
            const currentRun = activeRunIdRef.current
            if (currentRun && ev.run_id && ev.run_id !== currentRun) return
            // Late deltas from a finished/background run must not recreate a
            // live chat card after ChatPage has cleared its stream.
            if (ev.run_id && !currentRun && (et === 'stream_delta' || et === 'reasoning_delta')) return
            if (et === 'segment') {
              const seg = (ev.data || {}) as unknown as Segment
              if (seg && seg.segment_id) {
                buffer.current.segs.push(seg)
                setOrb(seg.kind === 'tool_call' ? 'executing' : seg.kind === 'verify' ? 'thinking' : 'executing')
                schedule()
              }
              return
            }
            if (et === 'reasoning_delta') {
              buffer.current.reason += ev.message || ''
              setOrb('thinking')
              schedule()
              return
            }
            if (et === 'stream_delta') {
              buffer.current.stream += ev.message || ''
              setOrb('executing')
              schedule()
              return
            }
            if (et.includes('task_done')) {
              // Ignore completion events from old/background runs.  They must not
              // clear or change the card belonging to the active chat run.
              const waiter = ev.run_id ? doneWaiters.current.get(ev.run_id) : undefined
              // A waiter can outlive the React state update that sets activeRunId;
              // still resolve it, but ignore unrelated background completions.
              if (ev.run_id && ev.run_id !== currentRun && !waiter) return
              if (ev.run_id) doneWaiters.current.delete(ev.run_id)
              waiter?.(ev.status || (et.includes('failed') ? 'failed' : 'completed'))
              onDone(ev.status)
              return
            }
            buffer.current.events.push(ev)
            schedule()
            if (et.includes('credentials_detected') || et.includes('clarification_needed') || et.includes('deploy') || et.includes('ssh')) {
              toast((ev.message || '').slice(0, 160), et.includes('failed') ? 'err' : 'info')
            }
            if (et.includes('search') || et.includes('browser')) setOrb('searching')
            else if (et.includes('tool') || et.includes('terminal') || et.includes('mcp') || et.includes('step') || et.includes('ssh') || et.includes('deploy') || et.includes('vision') || et.includes('research'))
              setOrb('executing')
            else if (et.includes('task_started') || et.includes('planning')) setOrb('thinking')
          } catch {}
        }
        ws.onclose = () => {
          if (!alive) return
          reconnect = window.setTimeout(connect, backoff)
          backoff = Math.min(backoff * 2, 2000)
        }
      } catch {}
    }
    connect()
    return () => {
      alive = false
      if (reconnect) clearTimeout(reconnect)
      if (batchTimer !== undefined) clearTimeout(batchTimer)
      if (batchRaf) cancelAnimationFrame(batchRaf)
      ws?.close()
    }
  }, [setOrb, pushOrb, toast])

  const clearStream = useCallback(() => {
    buffer.current = { stream: '', reason: '', events: [], segs: [] }
    setStreamText(''); setReasoningText(''); setSegments([])
  }, [])

  const refreshConversations = useCallback(async () => {
    const c = await get('/conversations')
    const list = c.conversations || []
    setConversations(list)
    setActiveConvId(prev => (prev && list.some((x: any) => x.id === prev)) ? prev : null)
    const p = await get('/providers').catch(() => ({ providers: [] }))
    setProviders(p.providers || [])
  }, [])

  const openConversation = useCallback(async (id: string) => {
    const c = await get(`/conversations/${id}`)
    setActiveConvId(id)
    setMessages(c.messages || [])
    setShowActivity(false)
  }, [])

  const newConversation = useCallback(() => {
    setActiveConvId(null); setMessages([]); setActiveRunId(null)
    clearStream(); setShowActivity(false)
    // Do not resurrect the previous run after an explicit New Chat + reload.
    try { sessionStorage.removeItem('magent.activeRun') } catch { /* storage may be disabled */ }
  }, [clearStream, setActiveRunId])

  useEffect(() => { refreshConversations().catch(() => {}) }, [refreshConversations])

  const deleteConversation = useCallback(async (id: string) => {
    await del(`/conversations/${id}`)
    await refreshConversations()
    if (activeRunIdRef.current) setActiveRunId(null)
    setActiveConvId(prev => {
      if (prev === id) { setMessages([]); clearStream(); return null }
      return prev
    })
    toast(lang === 'fa' ? 'گفتگو و تمام حافظه آن پاک شد' : 'Conversation and all its memory erased', 'ok')
  }, [refreshConversations, clearStream, setActiveRunId, toast, lang])

  const tr = useCallback((k: string) => translate(lang, k), [lang])

  const value = useMemo<Ctx>(() => ({ theme, setTheme, lang, setLang, tr, settings, reloadSettings,
    conversations, activeConvId, messages, setMessages, setActiveConvId,
    refreshConversations, openConversation, deleteConversation, newConversation,
    providers, model, setModel, showActivity, setShowActivity,
    orbState, activeRunId, setActiveRunId, waitTaskDone, clearStream, toast, toasts }),
    [theme, setTheme, lang, setLang, tr, settings, reloadSettings,
      conversations, activeConvId, messages, setActiveConvId,
      refreshConversations, openConversation, deleteConversation, newConversation,
      providers, model, showActivity,
      orbState, activeRunId, setActiveRunId, waitTaskDone, clearStream, toast, toasts])
  const live = useMemo<LiveCtx>(() => ({ events, streamText, reasoningText, segments }), [events, streamText, reasoningText, segments])
  return <AppCtx.Provider value={value}><LiveCtx.Provider value={live}>{children}</LiveCtx.Provider></AppCtx.Provider>
}
export const useApp = () => {
  const v = useContext(AppCtx)
  if (!v) throw new Error('useApp outside provider')
  return v
}
export const useLive = () => {
  const v = useContext(LiveCtx)
  if (!v) throw new Error('useLive outside provider')
  return v
}
