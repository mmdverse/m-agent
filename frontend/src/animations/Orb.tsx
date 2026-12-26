import React from 'react'
import SignalOrb from '../micro/SignalOrb'
import { useVoiceOrb } from '../micro/useVoiceOrb'
import { useApp } from '../stores/AppContext'

type OrbState = 'idle' | 'thinking' | 'searching' | 'executing' | 'completed' | 'error'

/** Exact React Bits Signal Orb with its own sky-blue cloud palette.
 *  Home sits in `listening`; chat moves between `thinking` and `speaking`.
 */
export const Orb: React.FC<{
  size?: number; showLabel?: boolean; chat?: boolean; streaming?: boolean
}> = ({ size = 92, showLabel = true, chat = false, streaming = false }) => {
  const { orbState, tr } = useApp()
  const voice = useVoiceOrb()
  const phase = voice.phase ?? (!chat ? 'listening'
    : (streaming || orbState === 'completed') ? 'speaking'
    : 'thinking')
  const labelKey = phase === 'listening' ? 'listening'
    : phase === 'speaking' ? 'speaking'
    : orbState === 'idle' ? 'thinking' : orbState
  const label = tr(labelKey)

  return (
    <div className="flex flex-col items-center gap-2 select-none" aria-label={label} role="img">
      <SignalOrb
        state={phase}
        level={voice.phase === 'speaking' ? voice.level ?? undefined : undefined}
        size={size}
        color="#2852f5"
        highlight="#7ec9ff"
        speed={chat ? 1.2 : 1}
        intensity={1.1}
        sensitivity={1.15}
        ariaLabel={label}
      />
      {showLabel && <span className="tracking-lux muted">{label}</span>}
    </div>
  )
}
