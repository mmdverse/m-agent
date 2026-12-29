/**
 * Agent state → motion targets.
 *
 * The globe never *invents* agent activity: each state comes from a real event of the
 * running turn (see `useAgentOrb`). This module only decides how a given state should
 * look, which keeps rendering logic and agent logic separate and makes the mapping
 * unit-testable.
 */
import type { OrbitalAgentState } from './types'

export interface MotionTargets {
  /** Multiplier on the base spin (1 = the configured spin). */
  spinMul: number
  /** Multiplier on the base text flow. */
  flowMul: number
  /** Rim/energy boost 0…1 — how "alive" the globe looks. */
  energy: number
  /** Milliseconds between soft waves in REASONING (0 = no automatic waves). */
  waveInterval: number
  /** Short, bounded visual disturbance (ERROR). */
  jitter: number
  /** Global opacity of the glyphs 0…1. */
  presence: number
}

const BASE: MotionTargets = {
  spinMul: 1,
  flowMul: 1,
  energy: 0.22,
  waveInterval: 0,
  jitter: 0,
  presence: 1,
}

/** Table kept explicit (and asserted by tests) so behaviour can be reviewed at a glance. */
export const STATE_TARGETS: Record<OrbitalAgentState, MotionTargets> = {
  IDLE: { ...BASE },
  THINKING: { ...BASE, spinMul: 1.7, flowMul: 1.35, energy: 0.4 },
  REASONING: { ...BASE, spinMul: 1.35, flowMul: 1.6, energy: 0.5, waveInterval: 2400 },
  TOOL_CALL: { ...BASE, spinMul: 2.0, flowMul: 1.9, energy: 0.72 },
  TOOL_RESULT: { ...BASE, spinMul: 1.5, flowMul: 1.5, energy: 0.55 },
  STREAMING: { ...BASE, spinMul: 1.2, flowMul: 2.4, energy: 0.6 },
  COMPLETED: { ...BASE, spinMul: 1.05, flowMul: 1.1, energy: 0.3 },
  ERROR: { ...BASE, spinMul: 0.7, flowMul: 0.8, energy: 0.5, jitter: 1 },
}

export function targetsFor(state: OrbitalAgentState): MotionTargets {
  return STATE_TARGETS[state] ?? BASE
}

/** A tool call gets a pulse; the latitude is a deterministic function of its name. */
export function pulseForEvent(kind: 'tool_call' | 'tool_result' | 'error' | 'wave'): {
  strength: number
  duration: number
} {
  switch (kind) {
    case 'tool_call':
      return { strength: 0.85, duration: 2100 }
    case 'tool_result':
      return { strength: 0.42, duration: 1200 }
    case 'error':
      return { strength: 0.7, duration: 900 }
    default:
      return { strength: 0.35, duration: 2600 }
  }
}

/** Time after which a COMPLETED/ERROR state falls back to IDLE (ms). */
export const SETTLE_AFTER_MS = 2600
