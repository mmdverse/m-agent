import React from 'react'
import SignalOrb from '../micro/SignalOrb'
import { useApp } from '../stores/AppContext'

type OrbState = 'idle' | 'thinking' | 'searching' | 'executing' | 'completed' | 'error'

/** React Bits Signal Orb driven by the app's local agent state. */
export const Orb: React.FC<{
  size?: number; showLabel?: boolean; chat?: boolean; streaming?: boolean
}> = ({ size = 92, showLabel = true, chat = false, streaming = false }) => {
  const { orbState, tr } = useApp()
  const phase = chat
    ? ((streaming || orbState === 'completed') ? 'speaking' : 'thinking')
    : (orbState === 'idle' || orbState === 'completed' || orbState === 'error' ? 'listening' : 'thinking')
  const labelKey = phase === 'listening' ? 'listening'
    : phase === 'speaking' ? 'speaking'
    : orbState === 'idle' ? 'thinking' : orbState
  const label = tr(labelKey)

  return (
    <div className="flex flex-col items-center gap-2 select-none" aria-label={label} role="img">
      <SignalOrb
        state={phase}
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
