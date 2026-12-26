import { useCallback, useEffect, useRef, useState } from 'react'

export type VoiceOrbEvent = {
  kind: 'listening' | 'partial' | 'final' | 'tone' | 'speaking' | 'level' | 'interrupted'
    | 'error' | 'state' | 'dictation_done'
  text?: string
  level?: number
  data?: Record<string, unknown>
}

export type VoiceOrb = {
  level: number | null
  phase: 'listening' | 'speaking' | null
  connected: boolean
  dictating: boolean
  speaking: boolean
  error: string | null
  dictate: () => Promise<string>
  speak: (text: string) => void
  stop: () => void
}

/** Connect to the 100% local magent-voice loopback event/command stream.
 *  - level (0..1) comes from played PCM amplitude -> SignalOrb.level word-synced ripples
 *  - listening/speaking -> calm listening waves in silence
 *  - dictate() drives local VAD + STT for the chat-box mic button (no cloud Web Speech API)
 */
export function useVoiceOrb(): VoiceOrb {
  const [level, setLevel] = useState<number | null>(null)
  const [phase, setPhase] = useState<'listening' | 'speaking' | null>(null)
  const [connected, setConnected] = useState(false)
  const [dictating, setDictating] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const pending = useRef<((text: string) => void) | null>(null)
  const speakingRef = useRef(false)

  useEffect(() => {
    let ws: WebSocket | null = null
    let timer: ReturnType<typeof setTimeout> | null = null
    let closed = false

    const connect = () => {
      if (closed) return
      try {
        const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
        ws = new WebSocket(`${scheme}//${window.location.host}/ws/voice-events`)
      } catch {
        timer = setTimeout(connect, 2500)
        return
      }
      wsRef.current = ws
      ws.onopen = () => setConnected(true)
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data) as VoiceOrbEvent
          if (msg.kind === 'level') setLevel(Math.max(0, Math.min(1, Number(msg.level) || 0)))
          else if (msg.kind === 'listening') {
            const on = msg.text === 'listening'
            setDictating(on)
            setPhase(on ? 'listening' : speakingRef.current ? 'speaking' : null)
            if (on) setLevel(0)
          } else if (msg.kind === 'speaking') { speakingRef.current = true; setSpeaking(true); setPhase('speaking'); setError(null) }
          else if (msg.kind === 'interrupted') { speakingRef.current = false; setSpeaking(false); setDictating(false); setPhase(null); setLevel(0) }
          else if (msg.kind === 'error') { setError(msg.text || 'Local voice engine error'); setDictating(false); setPhase(null) }
          else if (msg.kind === 'dictation_done') {
            setDictating(false)
            if (!speakingRef.current) setPhase(null)
            const done = pending.current
            pending.current = null
            done?.(msg.text || '')
          }
        } catch { /* ignore malformed frame */ }
      }
      ws.onclose = () => {
        setConnected(false)
        setDictating(false)
        speakingRef.current = false
        setSpeaking(false)
        wsRef.current = null
        if (pending.current) { const done = pending.current; pending.current = null; done('') }
        if (!closed) timer = setTimeout(connect, 2500)
      }
      ws.onerror = () => ws?.close()
    }
    connect()
    return () => { closed = true; if (timer) clearTimeout(timer); ws?.close(); wsRef.current = null }
  }, [])

  const send = useCallback((payload: Record<string, unknown>) => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(payload))
  }, [])

  const dictate = useCallback(() => new Promise<string>((resolve) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) { resolve(''); return }
    setError(null)
    setDictating(true)
    setPhase('listening')
    pending.current = resolve
    send({ cmd: 'dictate' })
    setTimeout(() => {
      if (pending.current === resolve) { pending.current = null; resolve('') }
    }, 20000)
  }), [send])

  const speak = useCallback((text: string) => { setError(null); send({ cmd: 'speak', text }) }, [send])
  const stop = useCallback(() => { speakingRef.current = false; setSpeaking(false); setDictating(false); setPhase(null); send({ cmd: 'stop' }) }, [send])

  return { level, phase, connected, dictating, speaking, error, dictate, speak, stop }
}
