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
  const cancelCapture = useRef<((abort: boolean) => void) | null>(null)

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
            cancelCapture.current = null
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
        cancelCapture.current?.(true)
        cancelCapture.current = null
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

  // Browser microphone capture (getUserMedia + Web Audio) -> local 16kHz PCM over
  // the same-origin WS to magent-voice's on-device Silero VAD + sherpa-onnx Whisper.
  // No Web Speech API and no cloud: recognition and TTS run entirely on the device.
  const dictate = useCallback(() => new Promise<string>((resolve) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) { resolve(''); return }
    setError(null)
    setDictating(true)
    setPhase('listening')
    pending.current = resolve

    let ended = false
    let stream: MediaStream | null = null
    let ac: AudioContext | null = null
    let src: MediaStreamAudioSourceNode | null = null
    let proc: ScriptProcessorNode | null = null
    let sink: GainNode | null = null

    const finish = (text: string) => {
      const done = pending.current
      pending.current = null
      done?.(text)
    }
    const cleanup = () => {
      try { proc?.disconnect(); src?.disconnect(); sink?.disconnect(); ac?.close() } catch { /* ignore */ }
      stream?.getTracks().forEach(t => t.stop())
      proc = null; src = null; sink = null; ac = null; stream = null
    }
    const stopCapture = (abort: boolean) => {
      if (ended) return
      ended = true
      cleanup()
      cancelCapture.current = null
      if (abort) { send({ cmd: 'stop' }); finish('') }
      else send({ cmd: 'dictate_end' })
    }
    cancelCapture.current = stopCapture

    setTimeout(() => { if (pending.current === resolve) stopCapture(true) }, 22000)

    if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === 'undefined') {
      // No browser mic available: fall back to Termux PulseAudio capture on the host.
      cancelCapture.current = null
      send({ cmd: 'dictate' })
      return
    }

    navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    }).then(async s => {
      if (ended) { s.getTracks().forEach(t => t.stop()); return }
      stream = s
      ac = new AudioContext()
      await ac.resume()
      if (ended) { cleanup(); return }
      src = ac.createMediaStreamSource(s)
      proc = ac.createScriptProcessor(4096, 1, 1)
      sink = ac.createGain()
      sink.gain.value = 0
      src.connect(proc)
      proc.connect(sink)
      sink.connect(ac.destination)
      send({ cmd: 'dictate_start' })

      let speechSeen = false
      let silenceMs = 0
      const started = Date.now()
      const rate = ac.sampleRate
      proc.onaudioprocess = e => {
        if (ended || !ac) return
        const input = e.inputBuffer.getChannelData(0)
        const ratio = rate / 16000
        const n = Math.max(1, Math.round(input.length / ratio))
        const out = new Int16Array(n)
        let sum = 0
        for (let i = 0; i < n; i++) {
          const v = Math.max(-1, Math.min(1, input[Math.min(input.length - 1, Math.floor(i * ratio))]))
          sum += v * v
          out[i] = v < 0 ? v * 0x8000 : v * 0x7fff
        }
        const level = Math.min(1, Math.sqrt(sum / n) * 6)
        setLevel(level)
        send({ cmd: 'level', level })
        if (level > 0.06) { speechSeen = true; silenceMs = 0 }
        else silenceMs += (n / 16000) * 1000
        let bin = ''
        for (let i = 0; i < n; i++) bin += String.fromCharCode(out[i] & 255, (out[i] >> 8) & 255)
        if (bin) send({ cmd: 'pcm', data: btoa(bin) })
        if ((speechSeen && silenceMs > 850) || Date.now() - started > 12000) stopCapture(false)
      }
    }).catch(err => {
      cancelCapture.current = null
      setError(err?.name === 'NotAllowedError'
        ? 'Microphone permission denied in browser'
        : err?.message || 'Browser microphone unavailable')
      finish('')
    })
  }), [send])

  const speak = useCallback((text: string) => { setError(null); send({ cmd: 'speak', text }) }, [send])
  const stop = useCallback(() => {
    cancelCapture.current?.(true)
    cancelCapture.current = null
    speakingRef.current = false
    setSpeaking(false)
    setDictating(false)
    setPhase(null)
    send({ cmd: 'stop' })
  }, [send])

  return { level, phase, connected, dictating, speaking, error, dictate, speak, stop }
}
