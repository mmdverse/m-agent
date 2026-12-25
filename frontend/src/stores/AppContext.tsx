import React, { createContext, useContext, useEffect, useMemo, useState, useCallback } from 'react'
import type { Event, Lang, ThemeMode } from '../types'
import { get, put } from '../services/api'
import { t as translate } from '../services/i18n'

interface Toast { id: number; text: string; kind: 'ok'|'err'|'info' }
interface Ctx {
  theme: ThemeMode; setTheme: (v: ThemeMode) => void
  lang: Lang; setLang: (v: Lang) => void
  tr: (k: string) => string
  settings: Record<string, any>; reloadSettings: () => void
  events: Event[]; streamText: string; reasoningText: string;
  orbState: 'idle'|'thinking'|'searching'|'executing'|'completed'|'error';
  activeRunId: string | null; setActiveRunId: (id: string | null) => void
  clearStream: () => void
  toast: (text: string, kind?: 'ok'|'err'|'info') => void
  toasts: Toast[]
}
const AppCtx = createContext<Ctx | null>(null)

function detectSystem(): 'dark'|'light' {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export const AppProvider: React.FC<{children: React.ReactNode}> = ({ children }) => {
  const [theme, setThemeState] = useState<ThemeMode>(() => (localStorage.getItem('magent.theme') as ThemeMode) || 'system')
  const [lang, setLangState] = useState<Lang>(() => (localStorage.getItem('magent.lang') as Lang) || 'fa')
  const [settings, setSettings] = useState<Record<string, any>>({})
  const [events, setEvents] = useState<Event[]>([])
  const [streamText, setStreamText] = useState("")
  const [reasoningText, setReasoningText] = useState("")
  const [orbState, setOrbState] = useState<Ctx['orbState']>('idle')
  const [activeRunId, setActiveRunId] = useState<string | null>(null)
  const [toasts, setToasts] = useState<Toast[]>([])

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

  const setTheme = (v: ThemeMode) => {
    setThemeState(v); put('/settings', { values: { theme: v } }).catch(() => {})
  }
  const setLang = (v: Lang) => {
    setLangState(v); put('/settings', { values: { language: v } }).catch(() => {})
  }

  // Live structured backend events over WebSocket
  useEffect(() => {
    let ws: WebSocket | null = null
    let timer: number | undefined
    const connect = () => {
      try {
        const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
        ws = new WebSocket(`${proto}//${location.host}/ws/events`)
        ws.onmessage = (m) => {
          try {
            const ev: Event = JSON.parse(m.data)
            if (ev.type === 'connected') return
            if (ev.type === 'reasoning_delta') { setReasoningText(prev => (prev + ev.message).slice(-8000)); setOrbState('thinking'); return }
            if (ev.type === 'stream_delta') { setStreamText(prev => (prev + ev.message).slice(-12000)); setOrbState('executing'); return }
            if (activeRunId && ev.run_id && ev.run_id !== activeRunId) return
            setEvents(prev => [...prev.slice(-199), ev])
            const et = ev.type || ''
            if (et.includes('credentials_detected') || et.includes('clarification_needed') || et.includes('deploy') || et.includes('ssh')) {
              toast(ev.message.slice(0, 160), et.includes('failed') ? 'err' : 'info')
            }
            if (et.includes('task_done')) {
              setStreamText('')
              setReasoningText('')
              setOrbState(ev.status === 'completed' ? 'completed' : 'error')
              setTimeout(() => setOrbState('idle'), 1600)
            } else if (et.includes('search') || et.includes('browser')) setOrbState('searching')
            else if (et.includes('tool') || et.includes('terminal') || et.includes('mcp') || et.includes('step') || et.includes('ssh') || et.includes('deploy') || et.includes('vision') || et.includes('research'))
              setOrbState('executing')
            else if (et.includes('task_started') || et.includes('planning')) setOrbState('thinking')
          } catch {}
        }
        ws.onclose = () => { timer = window.setTimeout(connect, 2500) }
      } catch {}
    }
    connect()
    return () => { if (timer) clearTimeout(timer); ws?.close() }
  }, [activeRunId])

  const clearStream = useCallback(() => { setStreamText(''); setReasoningText('') }, [])
  const tr = useCallback((k: string) => translate(lang, k), [lang])

  const value = useMemo(() => ({ theme, setTheme, lang, setLang, tr, settings, reloadSettings,
    events, streamText, reasoningText, clearStream, orbState, activeRunId, setActiveRunId, toast, toasts }),
    [theme, lang, tr, settings, reloadSettings, events, streamText, reasoningText, clearStream, orbState, activeRunId, toast, toasts])
  return <AppCtx.Provider value={value}>{children}</AppCtx.Provider>
}
export const useApp = () => {
  const v = useContext(AppCtx)
  if (!v) throw new Error('useApp outside provider')
  return v
}
