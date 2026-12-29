/**
 * Bridge between real agent execution and the globe.
 *
 * Nothing here predicts or simulates the model: every transition is derived from an event
 * that the backend actually emitted for the active run (`tool_call`, `tool_done`,
 * `stream_delta`, `reasoning_delta`, `task_done`, …) or from real streamed text.
 * A provider that never emits reasoning therefore never shows the REASONING state.
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import type { Event, Segment } from '../types'
import { latitudeFromKey } from './math3d'
import type { OrbitalAgentState } from './types'

export interface OrbSignalInput {
  events: Event[]
  segments: Segment[]
  streamText: string
  reasoningText: string
  busy: boolean
  error?: string | null
  /** Terminal outcome the page already knows about (kept for the settle window). */
  outcome?: 'completed' | 'error' | null
}

export interface OrbSignalOutput {
  state: OrbitalAgentState
  /** Increments whenever a new impact should be rendered. */
  pulseSignal: number
  /** Latitude of that impact, −1 bottom … +1 top. */
  pulseLatitude: number
  /** Human readable reason for the current state (debug/tests). */
  reason: string
}

const TOOL_CALL_TYPES = new Set(['tool_call', 'universal_tool_call', 'mcp_call'])
const TOOL_RESULT_TYPES = new Set(['tool_done', 'mcp_done', 'universal_tool_done'])

const isFailure = (e: Event) => ['failed', 'error', 'denied', 'timeout'].includes(String(e.status || ''))

/** Last event that says something about agent activity (stream deltas are noise here). */
export function lastMeaningfulEvent(events: Event[]): Event | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i]
    if (!e) continue
    if (e.type === 'stream_delta' || e.type === 'reasoning_delta') continue
    return e
  }
  return null
}

/**
 * Pure derivation — no timers, no randomness, fully unit-tested.
 * Order matters: a failure wins over everything, then an in-flight tool call, etc.
 */
export function deriveOrbSignal(input: OrbSignalInput): OrbSignalOutput & { event: Event | null } {
  const { events, segments, streamText, reasoningText, busy, error } = input
  const last = lastMeaningfulEvent(events)
  const lastSegment = segments.length ? segments[segments.length - 1] : null
  const pulseFrom = (name: string, id: string) => latitudeFromKey(`${name}:${id}`)
  const idle: OrbSignalOutput & { event: Event | null } = {
    state: 'IDLE',
    pulseSignal: 0,
    pulseLatitude: 0,
    reason: 'no activity',
    event: null,
  }

  if (error || input.outcome === 'error') {
    return { state: 'ERROR', pulseSignal: 0, pulseLatitude: 0, reason: 'run error', event: last }
  }
  if (input.outcome === 'completed') {
    // the run is over and the page holds the card open so the settle is visible
    return { state: 'COMPLETED', pulseSignal: 1, pulseLatitude: 0, reason: 'run completed', event: last }
  }
  if (last && last.type === 'task_done') {
    const failed = String(last.status || '') !== 'completed'
    return {
      state: failed ? 'ERROR' : 'COMPLETED',
      pulseSignal: 0,
      pulseLatitude: 0,
      reason: `task_done:${last.status}`,
      event: last,
    }
  }
  if (lastSegment && lastSegment.kind === 'tool_call' && lastSegment.status === 'running') {
    return {
      state: 'TOOL_CALL',
      pulseSignal: 1,
      pulseLatitude: pulseFrom(lastSegment.tool || 'tool', lastSegment.segment_id),
      reason: `segment tool_call:${lastSegment.tool || ''}`,
      event: last,
    }
  }
  if (last && TOOL_CALL_TYPES.has(last.type) && !isFailure(last)) {
    return {
      state: 'TOOL_CALL',
      pulseSignal: 1,
      pulseLatitude: pulseFrom(last.tool || last.agent || 'tool', last.id),
      reason: `event ${last.type}:${last.tool || ''}`,
      event: last,
    }
  }
  if (last && (TOOL_RESULT_TYPES.has(last.type) || (lastSegment?.kind === 'tool_result'))) {
    return {
      state: isFailure(last) ? 'ERROR' : 'TOOL_RESULT',
      pulseSignal: 1,
      pulseLatitude: pulseFrom(last.tool || lastSegment?.tool || 'result', last.id),
      reason: `result ${last.type}`,
      event: last,
    }
  }
  if (streamText && busy) {
    return { state: 'STREAMING', pulseSignal: 0, pulseLatitude: 0, reason: 'answer streaming', event: last }
  }
  if (reasoningText && busy) {
    // only when the provider really streams reasoning
    return { state: 'REASONING', pulseSignal: 0, pulseLatitude: 0, reason: 'reasoning stream', event: last }
  }
  if (busy) {
    return { state: 'THINKING', pulseSignal: 0, pulseLatitude: 0, reason: 'turn running', event: last }
  }
  if (last && ['task_started', 'step_started', 'planning'].includes(last.type)) {
    return { state: 'COMPLETED', pulseSignal: 0, pulseLatitude: 0, reason: 'stale start event', event: last }
  }
  return idle
}

/**
 * React binding: keeps the derived state stable between renders and turns *new* tool
 * events into single pulses (never one pulse per render).
 */
export function useAgentOrb(input: OrbSignalInput): OrbSignalOutput {
  const derived = useMemo(() => deriveOrbSignal(input), [input])
  const [pulseSignal, setPulseSignal] = useState(0)
  const [pulseLatitude, setPulseLatitude] = useState(0)
  const seen = useRef<string>('')

  useEffect(() => {
    if (!derived.pulseSignal || !derived.event) return
    const id = `${derived.event.id}:${derived.state}`
    if (seen.current === id) return
    seen.current = id
    setPulseLatitude(derived.pulseLatitude)
    setPulseSignal(n => n + 1)
  }, [derived])

  return {
    state: derived.state,
    pulseSignal,
    pulseLatitude,
    reason: derived.reason,
  }
}

/** Map the legacy coarse orbState onto the finer orbital states (fallback path). */
export function fromCoarseOrbState(state: string): OrbitalAgentState {
  switch (state) {
    case 'thinking':
      return 'THINKING'
    case 'searching':
    case 'executing':
      return 'TOOL_CALL'
    case 'completed':
      return 'COMPLETED'
    case 'error':
      return 'ERROR'
    default:
      return 'IDLE'
  }
}
