import React from 'react'
import { motion } from 'framer-motion'
import { useApp } from '../stores/AppContext'

/** Warm, state-driven orb with a live aura — reflects real backend run state. */
export const Orb: React.FC<{ size?: number; showLabel?: boolean }> = ({ size = 64, showLabel = true }) => {
  const { orbState, tr } = useApp()
  const cls = orbState === 'thinking' ? 'orb-think'
    : orbState === 'searching' ? 'orb-scan'
    : orbState === 'executing' ? 'orb-breathe'
    : orbState === 'completed' ? 'orb-glint'
    : 'orb-breathe'
  const label = tr(orbState === 'idle' ? 'idle' : orbState)
  const warm = orbState !== 'idle' && orbState !== 'error'
  return (
    <div className="flex flex-col items-center gap-2 select-none" aria-label={label}>
      <motion.div animate={{ scale: orbState === 'idle' ? 1 : 1.06 }}
        transition={{ type: 'spring', stiffness: 160, damping: 16 }}
        className="relative flex items-center justify-center rounded-full"
        style={{ width: size, height: size }}>
        {/* Breathing aura */}
        {warm && <div className={`orb-aura absolute -inset-[22%] rounded-full blur-xl`}
          style={{ background: orbState === 'searching'
            ? 'radial-gradient(circle, rgba(78,154,123,.45), transparent 70%)'
            : 'radial-gradient(circle, rgba(201,123,75,.48), transparent 70%)' }} />}
        {/* Outer matte ring */}
        <div className={`absolute inset-0 rounded-full border ${orbState === 'searching' ? 'orb-scan' : ''}`}
          style={{
            borderColor: orbState === 'error' ? 'var(--err)' : 'color-mix(in srgb, var(--accent) 45%, var(--border))',
            boxShadow: 'inset 0 1px 1px rgba(255,255,255,.28), 0 8px 26px -12px rgba(43,32,22,.45)',
          }} />
        {/* Warm smoked-glass core */}
        <div className={`absolute inset-[15%] rounded-full ${cls}`} style={{
          background: orbState === 'error'
            ? 'radial-gradient(circle at 32% 28%, rgba(255,255,255,.6), rgba(200,101,92,.55) 55%, rgba(120,45,40,.8))'
            : orbState === 'completed'
              ? 'radial-gradient(circle at 32% 28%, rgba(255,255,255,.85), rgba(104,180,148,.55) 45%, rgba(35,85,68,.85))'
              : 'radial-gradient(circle at 32% 26%, rgba(255,248,238,.95), rgba(226,166,110,.62) 42%, rgba(138,76,39,.85) 82%, rgba(43,32,22,.92))',
          border: '1px solid rgba(255,255,255,.28)',
          boxShadow: 'inset 0 2px 10px rgba(255,255,255,.35), inset 0 -6px 14px rgba(43,32,22,.35), 0 6px 20px -8px rgba(201,123,75,.5)',
        }} />
        {/* Specular highlight */}
        <div className="absolute top-[20%] left-[25%] w-[18%] h-[10%] rounded-full bg-white/70 blur-[2px]" />
        {(orbState === 'executing' || orbState === 'thinking') && (
          <div className="absolute inset-[22%] overflow-hidden rounded-full opacity-70">
            <div className="orb-line h-[1.5px] w-full bg-white/85" />
          </div>
        )}
        {orbState === 'completed' && (
          <div className="orb-glint absolute inset-[18%] rounded-full bg-gradient-to-br from-white/80 via-transparent to-transparent" />
        )}
      </motion.div>
      {showLabel && <span className="tracking-lux" style={{ color: 'var(--accent)' }}>{label}</span>}
    </div>
  )
}
