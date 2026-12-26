import { useEffect, useState } from 'react'

export type VoiceOrbEvent = {
  kind: 'listening' | 'partial' | 'final' | 'tone' | 'speaking' | 'level' | 'interrupted' | 'error' | 'state'
  text?: string
  level?: number
  data?: Record<string, unknown>
}

/** Subscribe to the 100% local magent-voice loopback event stream (ws://127.0.0.1).
 *  Returns a 0..1 amplitude level synced to played speech (drives SignalOrb.level
 *  word-by-word ripples) and a listening/speaking phase for calm silence waves.
 */
export function useVoiceOrb(port = 8766): { level: number | null; phase: 'listening' | 'speaking' | null } {
  const [level, setLevel] = useState<number | null>(null)
  const [phase, setPhase] = useState<'listening' | 'speaking' | null>(null)

  useEffect(() => {
    let ws: WebSocket | null = null
    let timer: ReturnType<typeof setTimeout> | null = null
    let closed = false

    const connect = () => {
      if (closed) return
      try {
        ws = new WebSocket(`ws://127.0.0.1:${port}/voice-events`)
      } catch {
        timer = setTimeout(connect, 2500)
        return
      }
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data) as VoiceOrbEvent
          if (msg.kind === 'level') setLevel(Math.max(0, Math.min(1, Number(msg.level) || 0)))
          else if (msg.kind === 'listening') {
            setPhase(msg.text === 'listening' ? 'listening' : null)
            if (msg.text === 'listening') setLevel(0)
          } else if (msg.kind === 'speaking') setPhase('speaking')
          else if (msg.kind === 'interrupted') { setPhase('listening'); setLevel(0) }
        } catch { /* ignore malformed frame */ }
      }
      ws.onclose = () => { if (!closed) timer = setTimeout(connect, 2500) }
      ws.onerror = () => { ws?.close() }
    }
    connect()
    return () => { closed = true; if (timer) clearTimeout(timer); ws?.close() }
  }, [port])

  return { level, phase }
}
