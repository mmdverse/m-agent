/**
 * Visual lab for MOrbitalCore (dev only, not part of the production bundle).
 * Vite serves it at /orb-preview.html; the Playwright compare script drives it.
 */
import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { MOrbitalCore } from './MOrbitalCore'
import type { MOrbitalCoreHandle, OrbitalAgentState, OrbitalLayout } from './types'

const qs = new URLSearchParams(typeof location !== 'undefined' ? location.search : '')
const num = (k: string, d: number) => (qs.has(k) ? Number(qs.get(k)) : d)

const STATES: OrbitalAgentState[] = [
  'IDLE', 'THINKING', 'REASONING', 'TOOL_CALL', 'TOOL_RESULT', 'STREAMING', 'COMPLETED', 'ERROR',
]

const Card: React.FC<{
  title: string
  layout: OrbitalLayout
  bands: number
  label: string
}> = ({ title, layout, bands, label }) => {
  const ref = useRef<MOrbitalCoreHandle | null>(null)
  const [state, setState] = useState<OrbitalAgentState>('IDLE')
  const [text, setText] = useState('M·AGENT · AUTONOMOUS · ')
  const [stats, setStats] = useState<{ fps: number; glyphs: number; quality: number } | null>(null)

  useEffect(() => {
    ;(window as any).__orb = (window as any).__orb || {}
    ;(window as any).__orb[label] = ref.current
  }, [label])

  return (
    <div className="card">
      <div className="label">{title}</div>
      <div className="stage" data-testid={`stage-${label}`}>
        <MOrbitalCore
          ref={ref}
          text={text}
          layout={layout}
          state={state}
          bands={num('bands', bands)}
          glyphScale={num('glyphScale', 0.72)}
          perspective={num('perspective', 0.3)}
          rim={num('rim', 0.24)}
          highlight={num('highlight', 0.35)}
          backOpacity={num('back', 0.3)}
          tilt={num('tilt', 24)}
          spin={num('spin', 0.05)}
          flow={num('flow', 0.3)}
          size={num('size', 0.84)}
          onStats={s => setStats({ fps: s.fps, glyphs: s.glyphs, quality: s.quality })}
        />
      </div>
      <div className="row">
        {STATES.map(s => (
          <button key={s} aria-pressed={state === s} onClick={() => setState(s)}>{s}</button>
        ))}
      </div>
      <div className="row">
        <button onClick={() => ref.current?.pulse(1)}>pulse north</button>
        <button onClick={() => ref.current?.pulse(0)}>pulse equator</button>
        <button onClick={() => ref.current?.pulse(-1)}>pulse south</button>
        <button onClick={() => { ref.current?.pulse(0.6); setTimeout(() => ref.current?.pulse(-0.4), 180); setTimeout(() => ref.current?.pulse(0.1), 360) }}>
          burst ×3
        </button>
        <button onClick={() => ref.current?.pause()}>pause</button>
        <button onClick={() => ref.current?.resume()}>resume</button>
      </div>
      <div className="row">
        <span className="label">text</span>
        <input
          value={text}
          onChange={e => setText(e.target.value)}
          style={{ flex: 1, background: 'var(--surface)', color: 'var(--text)', border: '1px solid var(--border)', borderRadius: 10, padding: '4px 8px', font: 'inherit' }}
        />
      </div>
      <div className="small">
        <span className="label">92px hero</span>
        <div style={{ width: 92, height: 92, flex: "0 0 auto" }} data-testid="hero-92">
          <MOrbitalCore text="mamad , just.a.dev · " state={state} bands={num("heroBands", 13)} glyphScale={num("heroScale", 0.78)}
            spacing={num("heroSpacing", 1.05)} perspective={0.34} rim={0.3} highlight={0.4} backOpacity={num("heroBack", 0.24)}
            size={0.97} spin={0.055} flow={0.34} ringCopies={num("heroCopies", 0)} />
        </div>
        <span className="label">72px</span>
        <div style={{ width: 72, height: 72, flex: "0 0 auto" }}>
          <MOrbitalCore text="M·AGENT · " state={state} bands={18} glyphScale={0.72} size={0.92} />
        </div>
        <span className="label">44px</span>
        <div style={{ width: 44, height: 44, flex: "0 0 auto" }}>
          <MOrbitalCore text="M·AGENT · " state={state} bands={18} glyphScale={0.8} size={0.96} />
        </div>
        <span className="label">28px</span>
        <div style={{ width: 28, height: 28, flex: "0 0 auto" }}>
          <MOrbitalCore text="M·AGENT · " state={state} bands={18} glyphScale={0.9} size={0.98} />
        </div>
        <span className="metrics">{stats ? `${stats.fps} fps · ${stats.glyphs} glyphs · q${stats.quality}` : '…'}</span>
      </div>
    </div>
  )
}

const App = () => (
  <>
    <Card title="Bands (reference default)" layout="bands" bands={18} label="bands" />
    <Card title="Scatter" layout="scatter" bands={18} label="scatter" />
  </>
)

createRoot(document.getElementById('grid')!).render(<App />)
