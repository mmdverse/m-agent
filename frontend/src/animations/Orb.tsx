import React from 'react'
import { motion } from 'framer-motion'
import { useApp } from '../stores/AppContext'

/** Sky-blue cloud orb with ChatGPT-voice-style soft breathing rings and drifting cloud layers. */
export const Orb: React.FC<{ size?: number; showLabel?: boolean }> = ({ size = 64, showLabel = true }) => {
  const { orbState, tr } = useApp()
  const label = tr(orbState === 'idle' ? 'idle' : orbState)
  const active = orbState !== 'idle' && orbState !== 'error'
  const fast = orbState === 'thinking' || orbState === 'executing'
  return (
    <div className="flex flex-col items-center gap-2 select-none" aria-label={label}>
      <motion.div animate={{ scale: active ? 1.05 : 1 }}
        transition={{ type: 'spring', stiffness: 150, damping: 18 }}
        className="relative flex items-center justify-center rounded-full"
        style={{ width: size, height: size }}>
        {/* Voice-conversation style expanding soft rings */}
        {active && [0, .9, 1.8].map((delay, i) => (
          <div key={i} className="voice-ring absolute inset-[8%] rounded-full"
            style={{ animationDelay: `${delay}s`,
              border: `1.5px solid color-mix(in srgb, var(--accent) ${45 - i * 10}%, transparent)`,
              background: 'radial-gradient(circle, color-mix(in srgb, var(--accent-2) 16%, transparent), transparent 70%)' }} />
        ))}
        {/* Sky-tinted glass shell */}
        <div className={`absolute inset-0 rounded-full overflow-hidden ${orbState === 'searching' ? 'orb-scan' : ''}`}
          style={{
            background: orbState === 'error'
              ? 'linear-gradient(145deg, #FDE7EB, #D96B7B)'
              : 'linear-gradient(145deg, #EBF8FF 0%, #B8E6FF 32%, #5EC2FF 72%, #2B8FD8 100%)',
            border: '1px solid color-mix(in srgb, var(--accent-2) 75%, transparent)',
            boxShadow: active
              ? 'inset 0 2px 12px rgba(255,255,255,.85), inset 0 -8px 18px rgba(24,110,170,.35), 0 10px 30px -8px rgba(56,161,232,.6)'
              : 'inset 0 2px 10px rgba(255,255,255,.8), 0 8px 24px -10px rgba(56,161,232,.45)',
          }}>
          {/* Drifting cloud layers */}
          <div className="absolute inset-[-18%]" style={{ filter: 'blur(5px)' }}>
            <div className={`cloud-morph absolute top-[4%] start-[-8%] w-[78%] h-[62%]`
              + ''} style={{
                background: 'radial-gradient(ellipse at 40% 40%, rgba(255,255,255,.98), rgba(220,244,255,.7) 55%, transparent 78%)',
                animationDuration: fast ? '4.2s' : '8s',
              }} />
            <div className="cloud-drift absolute bottom-[-6%] end-[-10%] w-[86%] h-[66%] rounded-full"
              style={{
                background: 'radial-gradient(ellipse at 55% 45%, rgba(255,255,255,.95), rgba(165,228,255,.65) 55%, transparent 80%)',
                animationDuration: fast ? '3.4s' : '6.5s',
              }} />
            <div className="cloud-drift-slow absolute top-[24%] start-[14%] w-[64%] h-[52%] rounded-full"
              style={{
                background: 'radial-gradient(ellipse, rgba(255,255,255,.9), rgba(125,211,252,.45) 60%, transparent 82%)',
                animationDuration: fast ? '2.9s' : '7.4s',
              }} />
          </div>
          {/* Soft sunlit highlight */}
          <div className="absolute top-[12%] start-[18%] w-[32%] h-[18%] rounded-full bg-white/80 blur-[3px]" />
          {orbState === 'completed' && (
            <div className="orb-glint absolute inset-0 rounded-full bg-gradient-to-br from-white/85 via-sky-200/30 to-transparent" />
          )}
        </div>
      </motion.div>
      {showLabel && <span className="tracking-lux" style={{ color: 'var(--accent)' }}>{label}</span>}
    </div>
  )
}
