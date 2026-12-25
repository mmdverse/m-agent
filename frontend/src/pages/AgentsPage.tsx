import React, { useEffect, useState } from 'react'
import { Bot, Plus, Check, X, Trash2, History } from 'lucide-react'
import { get, post, patch, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Textarea, Modal, Pill, SectionTitle, Empty } from '../components/UI'
import type { Agent, Provider } from '../types'

export const AgentsPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [agents, setAgents] = useState<Agent[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const [edit, setEdit] = useState<Agent | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [form, setForm] = useState({ name: '', description: '', system_prompt: '' })
  const [history, setHistory] = useState<any[] | null>(null)
  const load = () => Promise.all([get('/agents'), get('/providers')]).then(([a,p]) => { setAgents(a.agents||[]); setProviders(p.providers||[]) }).catch(() => {})
  useEffect(() => { load() }, [])
  const models = providers.flatMap(p => p.models.map(m => ({ id: m.id, label: `${p.name} · ${m.display_name}` })))

  return <div className="p-4 md:p-8 max-w-6xl mx-auto">
    <SectionTitle title={tr('agents')} subtitle={lang === 'fa' ? ' هماهنگی از طریق Orchestrator · قابل تنظیم' : 'Specialized agents coordinated via Orchestrator'}
      action={<Btn variant="primary" onClick={() => setCreateOpen(true)}><Plus size={16}/>{lang==='fa'?'عامل جدید':'New Agent'}</Btn>}/>
    <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
      {agents.map(a => <Card key={a.id} className="p-5 flex flex-col gap-3">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2"><Bot size={17} className="muted"/>
            <h3 className="font-medium">{a.name}</h3></div>
          <Pill tone={a.enabled ? 'solid' : 'neutral'}>{a.enabled ? 'ON' : 'OFF'}</Pill>
        </div>
        <p className="text-xs muted line-clamp-2">{a.description}</p>
        <div className="flex flex-wrap gap-1">{a.responsibilities.slice(0,3).map((r,i) => <Pill key={i}>{r}</Pill>)}</div>
        <div className="text-[11px] muted space-y-0.5">
          <div>{tr('tools')}: {a.available_tools.includes('*') ? 'All' : a.available_tools.length}</div>
          <div>Timeout: {a.timeout}s</div>
        </div>
        <div className="mt-auto flex flex-wrap gap-1.5 pt-2">
          <Btn size="sm" onClick={() => setEdit(a)}>{tr('edit')}</Btn>
          <Btn size="sm" variant="ghost" onClick={() => patch(`/agents/${a.id}`, { enabled: !a.enabled }).then(load)}>
            {a.enabled ? tr('disable') : tr('enable')}</Btn>
          <Btn size="sm" variant="ghost" onClick={() => get(`/agents/${a.id}/history`).then(r => setHistory(r.runs))} title="History"><History size={14}/></Btn>
          {!a.is_system && <Btn size="sm" variant="ghost" onClick={() => del(`/agents/${a.id}`).then(load)}><Trash2 size={14}/></Btn>}
        </div>
      </Card>)}
    </div>

    <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.name || ''} wide>
      {edit && <div className="space-y-3">
        <Field label={tr('edit') + ' · system prompt'}><Textarea rows={10} value={edit.system_prompt}
          onChange={e => setEdit({...edit, system_prompt: e.target.value})}/></Field>
        <div className="grid sm:grid-cols-2 gap-3">
          <Field label="Preferred model"><select className="w-full surface rounded-xl px-3 py-2.5 text-sm"
            value={edit.preferred_model || ''} onChange={e => setEdit({...edit, preferred_model: e.target.value || undefined})}>
            <option value="">Auto</option>{models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select></Field>
          <Field label="Timeout (s)"><Input type="number" value={edit.timeout} onChange={e => setEdit({...edit, timeout: Number(e.target.value)})}/></Field>
        </div>
        <Field label="Allowed tools (comma separated, * = all)">
          <Input value={edit.available_tools.join(', ')} onChange={e => setEdit({...edit, available_tools: e.target.value.split(',').map(s=>s.trim()).filter(Boolean)})}/>
        </Field>
        <Btn variant="primary" onClick={() => { const {id, ...rest} = edit; patch(`/agents/${id}`, rest).then(() => { toast('Saved','ok'); setEdit(null); load() }) }}>{tr('save')}</Btn>
      </div>}
    </Modal>

    <Modal open={createOpen} onClose={() => setCreateOpen(false)} title={lang==='fa'?'عامل سفارشی':'Custom Agent'}>
      <div className="space-y-3">
        <Field label={tr('name')}><Input value={form.name} onChange={e => setForm({...form, name:e.target.value})}/></Field>
        <Field label="Description"><Input value={form.description} onChange={e => setForm({...form, description:e.target.value})}/></Field>
        <Field label="System prompt"><Textarea rows={6} value={form.system_prompt} onChange={e => setForm({...form, system_prompt:e.target.value})}/></Field>
        <Btn variant="primary" className="w-full" onClick={() => post('/agents', form).then(() => { setCreateOpen(false); setForm({name:'',description:'',system_prompt:''}); load(); toast('Created','ok') })}>{tr('create')}</Btn>
      </div>
    </Modal>

    <Modal open={!!history} onClose={() => setHistory(null)} title="Agent execution history" wide>
      <div className="space-y-2 text-xs">
        {history?.map(r => <div key={r.id} className="surface rounded-xl p-3 flex items-center gap-2">
          <span className="tracking-lux">{r.status}</span><span className="flex-1 truncate">{r.input_summary}</span>
          <span className="muted">{r.started_at}</span>
        </div>)}
        {!history?.length && <div className="text-xs muted">No runs yet</div>}
      </div>
    </Modal>
  </div>
}
