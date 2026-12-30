import React, { useState } from 'react'
import { Plus, PlugZap, Check, X, Trash2, ChevronDown, RefreshCw, Star, Pencil } from 'lucide-react'
import { get, post, patch, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Modal, Pill, SectionTitle, Empty } from '../components/UI'
import type { Provider } from '../types'

export const ProvidersPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [providers, setProviders] = useState<Provider[]>([])
  const [open, setOpen] = useState(false)
  const [advOpen, setAdvOpen] = useState(false)
  const [form, setForm] = useState({ name: '', base_url: '', api_key: '', model_id: '', display_name: '' })
  const [advanced, setAdvanced] = useState({ context_length: 8192, max_output_tokens: 2048, temperature: 0.7, timeout: 0, retry_count: 1, priority: 50 })
  const [addModelFor, setAddModelFor] = useState<string | null>(null)
  const [modelForm, setModelForm] = useState({ model_id: '', display_name: '' })
  const [testResult, setTestResult] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [testingId, setTestingId] = useState<string | null>(null)
  const [testElapsed, setTestElapsed] = useState(0)

  const load = () => get('/providers').then(r => setProviders(r.providers || [])).catch(e => toast(e.message, 'err'))
  React.useEffect(() => { load() }, [])

  const create = async () => {
    setBusy(true)
    try {
      await post('/providers', { ...form, advanced })
      toast(lang === 'fa' ? 'ارائه‌دهنده اضافه شد' : 'Provider added', 'ok')
      setOpen(false); setForm({ name:'', base_url:'', api_key:'', model_id:'', display_name:'' }); load()
    } catch (e: any) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const testProvider = async (p: Provider) => {
    setBusy(true); setTestResult(null); setTestingId(p.id); setTestElapsed(0)
    const start = Date.now()
    const tick = window.setInterval(() => setTestElapsed(Math.floor((Date.now() - start) / 1000)), 250)
    try { const r = await post(`/providers/${p.id}/test`); setTestResult(r);
      const label = lang === 'fa' ? 'اتصال و پاسخ مدل تأیید شد' : 'Connection & model response verified'
      toast(r.healthy ? `${label} · ${Math.round(r.latency_ms || 0)} ms` : (r.error || 'Test failed'), r.healthy ? 'ok' : 'err'); load()
    } catch (e: any) { toast(e.message, 'err') } finally {
      window.clearInterval(tick); setTestingId(null); setBusy(false)
    }
  }
  const fetchModels = async (p: Provider) => {
    try {
      const r = await post(`/providers/${p.id}/fetch-models`)
      if (r.supported) {
        const newOnes = r.new_models || []
        for (const mid of newOnes.slice(0, 30)) await post(`/providers/${p.id}/models`, { model_id: mid, display_name: mid })
        toast(`${newOnes.length} ${lang === 'fa' ? 'مدل دریافت شد' : 'models imported'}`, 'ok'); load()
      } else toast(r.error || 'Model discovery unsupported', 'info')
    } catch (e: any) { toast(e.message, 'err') }
  }
  const addModel = async () => {
    try { await post(`/providers/${addModelFor}/models`, modelForm); setAddModelFor(null); setModelForm({model_id:'',display_name:''}); load(); toast('OK','ok') }
    catch (e: any) { toast(e.message, 'err') }
  }

  return <div className="p-4 md:p-8 max-w-6xl mx-auto">
    <SectionTitle title={tr('providers')}
      subtitle={lang === 'fa' ? 'یک ارائه‌دهنده، چندین مدل · فقط چهار فیلد الزامی · کلیدها فقط در backend' : 'One provider, many models · four required fields · keys stay backend-only'}
      action={<Btn variant="primary" onClick={() => setOpen(true)}><Plus size={16}/>{tr('addProvider')}</Btn>}/>

    {!providers.length && <Empty icon={<PlugZap size={30}/>} title={tr('noProviders')}
      action={<Btn variant="primary" onClick={() => setOpen(true)}><Plus size={16}/>{tr('addProvider')}</Btn>}/>}

    <div className="grid md:grid-cols-2 gap-4">
      {providers.map(p => <Card key={p.id} className="p-5 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2"><h3 className="font-medium truncate">{p.name}</h3>
              <Pill>{p.status}</Pill></div>
            <div className="text-xs muted truncate mt-1" dir="ltr">{p.base_url}</div>
          </div>
          <div className="flex gap-1"><Btn size="sm" variant="ghost" onClick={() => fetchModels(p)} title={tr('fetchModels')}><RefreshCw size={15}/></Btn>
            <Btn size="sm" variant="ghost" onClick={() => del(`/providers/${p.id}`).then(load)} title={tr('delete')}><Trash2 size={15}/></Btn></div>
        </div>
        <div className="flex flex-wrap gap-2 text-[11px] muted">
          <Pill>{p.model_count} {tr('files').toLowerCase() === 'files' ? 'models' : 'مدل'}</Pill>
          <Pill>Key: {p.api_key_masked}</Pill>
          {p.default_model && <Pill tone="solid"><Star size={10}/> {p.default_model.display_name}</Pill>}
        </div>
        {p.last_error && <div className="text-xs surface rounded-xl p-2.5 line-clamp-2">{p.last_error}</div>}
        <div className="space-y-1.5">
          {p.models.map(m => <div key={m.id} className="flex items-center gap-2 surface rounded-xl px-3 py-2 text-xs">
            <span className="truncate flex-1 font-medium">{m.display_name}</span>
            <span className="muted truncate max-w-[35%]" dir="ltr">{m.model_id}</span>
            <Pill>{m.status}</Pill>
            <button title={tr('setDefault')} onClick={() => patch(`/models/${m.id}`, { is_default: true }).then(load)}
              className={m.is_default ? 'text-ink dark:text-ivory' : 'muted'}><Star size={13}/></button>
            <button title={tr('enable')} onClick={() => patch(`/models/${m.id}`, { enabled: !m.enabled }).then(load)} className="muted">
              {m.enabled ? <Check size={13}/> : <X size={13}/>}</button>
            <button title={tr('delete')} onClick={() => del(`/models/${m.id}`).then(load)} className="muted"><Trash2 size={12}/></button>
          </div>)}
        </div>
        <div className="flex flex-wrap gap-2 pt-1">
          <Btn size="sm" onClick={() => setAddModelFor(p.id)}><Plus size={13}/>{tr('addModel')}</Btn>
          <Btn size="sm" onClick={() => testProvider(p)} disabled={busy}>
            {testingId === p.id
              ? <><RefreshCw size={13} className="animate-spin"/>{lang === 'fa' ? 'در حال تست' : 'Testing'}… {testElapsed}s</>
              : <><PlugZap size={13}/>{tr('testConnection')}</>}
          </Btn>
          <Btn size="sm" variant="ghost" onClick={() => patch(`/providers/${p.id}`, { enabled: !p.enabled }).then(load)}>
            {p.enabled ? tr('disable') : tr('enable')}</Btn>
        </div>
      </Card>)}
    </div>

    <Modal open={open} onClose={() => setOpen(false)} title={tr('addProvider')}>
      <div className="space-y-4">
        <div className="grid sm:grid-cols-2 gap-3">
          <Field label={tr('name') + ' *'}><Input value={form.name} onChange={e => setForm({...form, name:e.target.value})} placeholder="My Provider"/></Field>
          <Field label={tr('displayName')}><Input value={form.display_name} onChange={e => setForm({...form, display_name:e.target.value})} placeholder="Optional"/></Field>
        </div>
        <Field label={tr('baseUrl') + ' *'} hint="https://api.example.com/v1">
          <Input dir="ltr" value={form.base_url} onChange={e => setForm({...form, base_url:e.target.value})} placeholder="https://api.example.com/v1"/>
        </Field>
        <Field label={tr('apiKey') + ' *'} hint={lang === 'fa' ? ' کلید فقط در backend ذخیره و هرگز در مرورگر نمایش داده نمی‌شود' : 'Stored backend-only; never exposed to browser'}>
          <Input dir="ltr" type="password" value={form.api_key} onChange={e => setForm({...form, api_key:e.target.value})} placeholder="sk-…"/>
        </Field>
        <Field label={tr('modelId') + ' *'}><Input dir="ltr" value={form.model_id} onChange={e => setForm({...form, model_id:e.target.value})} placeholder="model-name"/></Field>
        <div>
          <button onClick={() => setAdvOpen(!advOpen)} className="flex items-center gap-1.5 text-xs muted hover:opacity-80">
            <ChevronDown size={14} className={advOpen ? 'rotate-180 transition' : 'transition'}/>{tr('advanced')}
          </button>
          {advOpen && <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3 surface rounded-xl p-3">
            {(['context_length','max_output_tokens','temperature','timeout','retry_count','priority'] as const).map(k =>
              <Field key={k} label={k}><Input type="number" step="any" value={(advanced as any)[k]}
                onChange={e => setAdvanced({...advanced, [k]: Number(e.target.value)})}/></Field>)}
          </div>}
        </div>
        <Btn variant="primary" className="w-full" onClick={create} disabled={busy}>{tr('addProvider')}</Btn>
      </div>
    </Modal>

    <Modal open={!!addModelFor} onClose={() => setAddModelFor(null)} title={tr('addModel')}>
      <div className="space-y-3">
        <Field label={tr('modelId')}><Input dir="ltr" value={modelForm.model_id} onChange={e => setModelForm({...modelForm, model_id:e.target.value})}/></Field>
        <Field label={tr('displayName')}><Input value={modelForm.display_name} onChange={e => setModelForm({...modelForm, display_name:e.target.value})}/></Field>
        <Btn variant="primary" className="w-full" onClick={addModel}>{tr('save')}</Btn>
      </div>
    </Modal>

    <Modal open={!!testResult} onClose={() => setTestResult(null)} title={tr('testConnection')}>
      {testResult && <div className="space-y-2 text-xs">
        {['reachable','authenticated','model_available','model_responded','healthy'].map(k =>
          <div key={k} className="flex justify-between surface rounded-lg px-3 py-2">
            <span>{k}</span><span>{testResult[k] ? <Check size={14}/> : <X size={14}/>}</span></div>)}
        <div className="surface rounded-lg px-3 py-2">latency: {testResult.latency_ms} ms</div>
        {testResult.sample && <div className="surface rounded-lg px-3 py-2" dir="ltr">{testResult.sample}</div>}
        {testResult.error && <div className="surface rounded-lg px-3 py-2">{testResult.error}</div>}
      </div>}
    </Modal>
  </div>
}
