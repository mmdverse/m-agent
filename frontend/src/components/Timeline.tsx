import React from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Check, Loader2, X, Circle, Terminal, Search, Bot, Clock } from 'lucide-react'
import type { Event } from '../types'
import { useApp } from '../stores/AppContext'
import { get } from '../services/api'
import { Pill } from './UI'
import { MOrbitalCore } from '../orb/MOrbitalCore'
import { fromCoarseOrbState } from '../orb/agentOrb'

export const ActivityPanel: React.FC<{ events: Event[] }> = ({ events }) => {
  const { tr } = useApp()
  const recent = events.slice(-10).reverse()
  return <div className="space-y-2 min-w-0">
    <div className="flex items-center justify-between px-0.5"><span className="tracking-lux muted">{tr('activity')}</span>
      <span className="text-[11px] muted">{recent.length}</span></div>
    <AnimatePresence initial={false}>
      {recent.map(ev => {
        const Icon = ev.tool?.includes('search') ? Search : ev.tool?.includes('terminal') ? Terminal : Bot
        const ok = ev.status === 'completed'
        const bad = ['failed','error','denied','timeout'].includes(ev.status || '')
        const cmd = String(ev.data?.command || '')
        const out = String(ev.data?.output || '')
        const err = String(ev.data?.error || '')
        return <motion.div key={ev.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
          className="flex items-start gap-2.5 surface rounded-xl px-3 py-2.5 text-xs min-w-0">
          <div className="mt-0.5 shrink-0" style={{ color: ok ? 'var(--ok)' : bad ? 'var(--err)' : 'var(--accent)' }}>
            {ok ? <Check size={14}/> : bad ? <X size={14}/> : ev.status === 'running' ? <Loader2 size={14} className="animate-spin"/> : <Circle size={12}/>}
          </div>
          <div className="min-w-0 flex-1">
            <div className="leading-snug break-words flex items-start gap-1.5"><Icon size={12} className="muted shrink-0 mt-0.5"/>{ev.message}</div>
            {(ev.agent || ev.tool) && <div className="text-[10px] muted mt-1 truncate">{ev.agent || ''} {ev.tool ? `· ${ev.tool}` : ''}</div>}
            {(cmd || out || err) && <details className="mt-1.5 min-w-0 max-w-full">
              <summary className="text-[10px] accent-text cursor-pointer select-none">{tr('runDetails')}</summary>
              {cmd && <pre className="mt-1 text-[10px] muted whitespace-pre-wrap break-all max-w-full">{cmd}</pre>}
              {(out || err) && <pre className="mt-1 text-[10px] muted whitespace-pre-wrap break-all max-w-full max-h-40 overflow-y-auto">{err || out}</pre>}
            </details>}
          </div>
        </motion.div>
      })}
    </AnimatePresence>
    {!recent.length && <div className="text-xs muted surface rounded-xl px-3 py-4 text-center">{tr('noActivity')}</div>}
  </div>
}

export const TaskTimeline: React.FC<{ task: any; onClose: () => void }> = ({ task, onClose }) => {
  const { tr } = useApp()
  const [events, setEvents] = React.useState<any[]>([])
  const [loading, setLoading] = React.useState(true)
  React.useEffect(() => {
    if (task?.id) get(`/tasks/${task.id}/timeline`).then(r => setEvents(r.events || [])).catch(() => {}).finally(() => setLoading(false))
  }, [task?.id])
  const orbState = task?.status === 'running' ? 'THINKING'
    : task?.status === 'failed' ? 'ERROR'
    : task?.status === 'completed' ? 'COMPLETED'
    : fromCoarseOrbState(task?.status || 'idle')
  const lastTool = React.useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i]
      if (e?.kind === 'tool_call' || e?.kind === 'tool_result') return e
    }
    return null
  }, [events])
  return <div className="space-y-3 min-w-0">
    <div className="flex items-center justify-between gap-2 flex-wrap">
      <span className="flex items-center gap-2 min-w-0">
        <MOrbitalCore
          className="shrink-0 w-7 h-7"
          text="M·AGENT · RUN · "
          state={orbState}
          pulseSignal={lastTool ? events.length : 0}
          bands={11}
          glyphScale={0.66}
          size={0.96}
          perspective={0.4}
          ariaLabel={`run ${task?.status || 'inspect'}`}
        />
        <span className="tracking-lux muted break-all">RUN · {task?.id}</span>
      </span>
      <Pill tone={task?.status === 'completed' ? 'ok' : task?.status === 'failed' ? 'err' : 'accent'}>{task?.status || 'inspect'}</Pill></div>
    <div className="surface rounded-xl p-3 text-xs space-y-1.5">
      {task?.selection_reason && <div className="muted"><b className="text-ink dark:text-ivory">Router:</b> {task.selection_reason}</div>}
      {task?.fallback_reason && <div className="muted"><b className="text-ink dark:text-ivory">Fallback:</b> {task.fallback_reason}</div>}
      {!task?.selection_reason && !task?.fallback_reason && <div className="muted flex items-center gap-1.5"><Clock size={12}/>{tr('runDetails')}</div>}
    </div>
    {loading && <div className="shimmer h-10 rounded-xl surface"/>}
    <div className="space-y-1.5 max-h-[55dvh] overflow-y-auto">
      {events.map((e, i) => <details key={`${e.id}-${i}`} className="surface rounded-xl px-3 py-2.5 text-xs min-w-0">
        <summary className="cursor-pointer flex items-center gap-2 list-none">
          <span className="tracking-lux muted shrink-0">{e.kind}</span>
          <span className="truncate flex-1 min-w-0">{e.title}</span>
          <span className="muted shrink-0">{e.status}</span>
        </summary>
        {(e.result || e.error) && <pre className="mt-2 whitespace-pre-wrap break-all muted text-[11px] max-w-full overflow-x-auto">{e.result || e.error}</pre>}
      </details>)}
      {!loading && !events.length && <div className="text-xs muted text-center py-4">{tr('noActivity')}</div>}
    </div>
  </div>
}
