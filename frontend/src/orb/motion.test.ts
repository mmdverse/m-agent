import { describe, expect, it } from 'vitest'
import { STATE_TARGETS, SETTLE_AFTER_MS, pulseForEvent, targetsFor } from './motion'
import type { OrbitalAgentState } from './types'

const STATES: OrbitalAgentState[] = [
  'IDLE', 'THINKING', 'REASONING', 'TOOL_CALL', 'TOOL_RESULT', 'STREAMING', 'COMPLETED', 'ERROR',
]

describe('agent state → motion', () => {
  it('defines every state', () => {
    for (const s of STATES) expect(STATE_TARGETS[s]).toBeTruthy()
  })

  it('spins up when thinking and harder on a tool call', () => {
    expect(targetsFor('THINKING').spinMul).toBeGreaterThan(targetsFor('IDLE').spinMul)
    expect(targetsFor('TOOL_CALL').spinMul).toBeGreaterThan(targetsFor('THINKING').spinMul)
  })

  it('streams the text fastest while an answer is streaming', () => {
    const flow = STATES.map(s => targetsFor(s).flowMul)
    expect(targetsFor('STREAMING').flowMul).toBe(Math.max(...flow))
  })

  it('only REASONING emits automatic soft waves', () => {
    for (const s of STATES) {
      if (s === 'REASONING') expect(targetsFor(s).waveInterval).toBeGreaterThan(0)
      else expect(targetsFor(s).waveInterval).toBe(0)
    }
  })

  it('keeps ERROR as a short, bounded disturbance', () => {
    expect(targetsFor('ERROR').jitter).toBe(1)
    for (const s of STATES.filter(x => x !== 'ERROR')) expect(targetsFor(s).jitter).toBe(0)
    expect(SETTLE_AFTER_MS).toBeLessThan(4000)
  })

  it('settles back to the idle baseline after completion', () => {
    expect(targetsFor('IDLE').spinMul).toBe(1)
    expect(targetsFor('COMPLETED').spinMul).toBeLessThan(targetsFor('TOOL_CALL').spinMul)
  })

  it('always returns a sane presence value', () => {
    for (const s of STATES) {
      const p = targetsFor(s).presence
      expect(p).toBeGreaterThan(0)
      expect(p).toBeLessThanOrEqual(1)
    }
  })

  it('gives tool calls a stronger pulse than tool results', () => {
    expect(pulseForEvent('tool_call').strength).toBeGreaterThan(pulseForEvent('tool_result').strength)
    expect(pulseForEvent('tool_call').duration).toBeGreaterThan(pulseForEvent('tool_result').duration)
  })
})
