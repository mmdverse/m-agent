import React from 'react'
import { get, post } from '../services/api'

export interface ApprovalItem { tier: string; rule: string; action: string; tool?: string }
export interface ApprovalBatch {
  id: string; run_id?: string; items: ApprovalItem[];
  options: string[]; status: string;
}

/** Runtime-driven confirmation UI (never model-driven). Batched per turn. */
export const ApprovalPanel: React.FC<{ runId?: string }> = ({ runId }) => {
  const [pending, setPending] = React.useState<ApprovalBatch[]>([])
  React.useEffect(() => {
    let alive = true
    const poll = () => get(`/runtime/approvals${runId ? `?run_id=${encodeURIComponent(runId)}` : ''}`)
      .then(r => { if (alive) setPending(r.pending || []) }).catch(() => {})
    poll()
    const id = setInterval(poll, 1500)
    return () => { alive = false; clearInterval(id) }
  }, [runId])

  if (!pending.length) return null
  const decide = (batch: ApprovalBatch, duration: string, approved: boolean) => {
    post(`/runtime/approvals/${batch.id}/decide`, { duration, approved })
      .then(() => setPending(prev => prev.filter(b => b.id !== batch.id))).catch(() => {})
  }
  return <div className="space-y-2" data-testid="runtime-approvals">
    {pending.map(b => <div key={b.id} className="surface rounded-xl p-3 text-xs space-y-2">
      <div className="font-medium">Runtime confirmation · {b.items.map(i => i.rule).join(', ')}</div>
      {b.items.map((i, idx) => <div key={idx} className="muted break-all text-[11px]">
        <span className="font-mono">{i.tier}</span> {i.rule}: {i.action}
      </div>)}
      <div className="flex flex-wrap gap-1.5 pt-1">
        <button className="px-2 py-1 rounded-lg surface text-[11px]" onClick={() => decide(b, 'once', true)}>Once</button>
        <button className="px-2 py-1 rounded-lg surface text-[11px]" onClick={() => decide(b, 'session', true)}>This session</button>
        <button className="px-2 py-1 rounded-lg surface text-[11px]" onClick={() => decide(b, 'workspace', true)}>This workspace</button>
        <button className="px-2 py-1 rounded-lg surface text-[11px]" onClick={() => decide(b, 'once', false)}>Deny</button>
      </div>
    </div>)}
  </div>
}
