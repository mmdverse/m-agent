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
  const wsRef = useRef<WebSocket | null>(null)
  const pending = useRef<((text: string) => void) | null>(null)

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
            setPhase(msg.text === 'listening' ? 'listening' : null)
            if (msg.text === 'listening') setLevel(0)
          } else if (msg.kind === 'speaking') setPhase('speaking')
          else if (msg.kind === 'interrupted') { setPhase('listening'); setLevel(0) }
          else if (msg.kind === 'dictation_done') {
            const done = pending.current
            pending.current = null
            done?.(msg.text || '')
          }
        } catch { /* ignore malformed frame */ }
      }
      ws.onclose = () => {
        setConnected(false)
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
    pending.current = resolve
    send({ cmd: 'dictate' })
    setTimeout(() => {
      if (pending.current === resolve) { pending.current = null; resolve('') }
    }, 20000)
  }), [send])

  const speak = useCallback((text: string) => send({ cmd: 'speak', text }), [send])
  const stop = useCallback(() => send({ cmd: 'stop' }), [send])

  return { level, phase, connected, dictate, speak, stop }
}
