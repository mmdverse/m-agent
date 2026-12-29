import { describe, expect, it } from 'vitest'
import { deriveOrbSignal, fromCoarseOrbState, lastMeaningfulEvent } from './agentOrb'
import type { Event, Segment } from '../types'

const ev = (over: Partial<Event>): Event => ({
  id: over.id || 'e1', type: over.type || 'note', timestamp: over.timestamp || '2026-12-29T00:00:00Z',
  status: over.status || 'info', message: over.message || '', tool: over.tool, agent: over.agent,
  run_id: over.run_id || 'run-1', data: over.data,
})
const seg = (over: Partial<Segment>): Segment => ({
  segment_id: over.segment_id || 's1', run_id: 'run-1', seq: over.seq ?? 1,
  kind: over.kind || 'think', status: over.status || 'running', title: over.title || 't', tool: over.tool,
})
const base = { events: [] as Event[], segments: [] as Segment[], streamText: '', reasoningText: '', busy: false, error: null }

describe('deriveOrbSignal', () => {
  it('is IDLE with nothing running', () => {
    expect(deriveOrbSignal(base).state).toBe('IDLE')
  })

  it('is THINKING while a turn runs without real reasoning tokens', () => {
    const out = deriveOrbSignal({ ...base, busy: true })
    expect(out.state).toBe('THINKING')
    expect(out.pulseSignal).toBe(0)
  })

  it('never fakes REASONING — it needs real reasoning text', () => {
    expect(deriveOrbSignal({ ...base, busy: true, reasoningText: '' }).state).toBe('THINKING')
    expect(deriveOrbSignal({ ...base, busy: true, reasoningText: 'step 1' }).state).toBe('REASONING')
  })

  it('streams when the answer text is arriving', () => {
    const out = deriveOrbSignal({ ...base, busy: true, streamText: 'hello', reasoningText: 'r' })
    expect(out.state).toBe('STREAMING')
  })

  it('reacts to a real tool_call event with a pulse in range', () => {
    const out = deriveOrbSignal({ ...base, busy: true, events: [ev({ type: 'tool_call', tool: 'terminal_execute', status: 'running' })] })
    expect(out.state).toBe('TOOL_CALL')
    expect(out.pulseSignal).toBe(1)
    expect(out.pulseLatitude).toBeGreaterThanOrEqual(-1)
    expect(out.pulseLatitude).toBeLessThanOrEqual(1)
  })

  it('shows TOOL_RESULT when the tool finishes', () => {
    const out = deriveOrbSignal({ ...base, busy: true, events: [ev({ type: 'tool_done', tool: 'terminal_execute', status: 'completed' })] })
    expect(out.state).toBe('TOOL_RESULT')
    expect(out.pulseSignal).toBe(1)
  })

  it('treats a failed tool as an error', () => {
    const out = deriveOrbSignal({ ...base, busy: true, events: [ev({ type: 'tool_done', status: 'failed' })] })
    expect(out.state).toBe('ERROR')
  })

  it('follows the running tool segment', () => {
    const out = deriveOrbSignal({ ...base, busy: true, segments: [seg({ kind: 'tool_call', status: 'running', tool: 'search_web' })] })
    expect(out.state).toBe('TOOL_CALL')
  })

  it('completes and errors from the real task_done event', () => {
    expect(deriveOrbSignal({ ...base, events: [ev({ type: 'task_done', status: 'completed' })] }).state).toBe('COMPLETED')
    expect(deriveOrbSignal({ ...base, events: [ev({ type: 'task_done', status: 'failed' })] }).state).toBe('ERROR')
  })

  it('surfaces a run error above everything else', () => {
    const out = deriveOrbSignal({ ...base, busy: true, error: 'boom', events: [ev({ type: 'tool_call', tool: 'x' })] })
    expect(out.state).toBe('ERROR')
  })

  it('ignores stream deltas when looking for the last activity', () => {
    const events = [ev({ type: 'tool_done', id: 'a' }), ev({ type: 'stream_delta', id: 'b' })]
    expect(lastMeaningfulEvent(events)?.id).toBe('a')
  })

  it('maps the legacy coarse orb state', () => {
    expect(fromCoarseOrbState('thinking')).toBe('THINKING')
    expect(fromCoarseOrbState('searching')).toBe('TOOL_CALL')
    expect(fromCoarseOrbState('executing')).toBe('TOOL_CALL')
    expect(fromCoarseOrbState('completed')).toBe('COMPLETED')
    expect(fromCoarseOrbState('error')).toBe('ERROR')
    expect(fromCoarseOrbState('idle')).toBe('IDLE')
  })
})

describe('terminal outcome', () => {
  const base = { events: [] as never[], segments: [], streamText: '', reasoningText: '', busy: true }

  it('shows COMPLETED while the page holds the finished card open', () => {
    const out = deriveOrbSignal({ ...base, outcome: 'completed' })
    expect(out.state).toBe('COMPLETED')
    expect(out.reason).toBe('run completed')
  })

  it('lets a failure win over the completed hold', () => {
    const out = deriveOrbSignal({ ...base, outcome: 'completed', error: 'boom' })
    expect(out.state).toBe('ERROR')
  })

  it('is inert when no outcome is supplied', () => {
    expect(deriveOrbSignal({ ...base }).state).toBe('THINKING')
  })
})
