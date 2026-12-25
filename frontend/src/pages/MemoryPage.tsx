import React, { useEffect, useState } from 'react'
import { Brain, Plus, Trash2, Search, AlertTriangle } from 'lucide-react'
import { get, post, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Textarea, Modal, Pill, SectionTitle, Empty } from '../components/UI'
import type { MemoryItem } from '../types'

export const MemoryPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [items, setItems] = useState<MemoryItem[]>([])
  const [category, setCategory] = useState('')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ category:'long_term', content:'', importance:0.5, tags:'' })
  const load = () => get(`/memory?${category ? 'category='+category : ''}${q ? '&q='+encodeURIComponent(q) : ''}`)
    .then(r => setItems(r.memories || [])).catch(e => toast(e.message,'err'))
  useEffect(() => { load() }, [category])

  return <div className="p-4 md:p-8 max-w-5xl mx-auto">
    <SectionTitle title={tr('memory')} subtitle={lang==='fa'?'حافظه پایدار با بازیابی مرتبط و تشخیص تعارض':'Persistent memory with relevance retrieval and conflict detection'}
      action={<Btn variant="primary" onClick={() => setOpen(true)}><Plus size={16}/>{tr('create')}</Btn>}/>
    <div className="flex flex-wrap gap-2 mb-4">
      {['','working','conversation','long_term','project','execution'].map(c =>
        <button key={c} onClick={() => setCategory(c)}
          className={`px-3 py-1.5 rounded-full text-xs surface ${category===c ? 'bg-ink text-porcelain dark:bg-ivory dark:text-obsidian' : ''}`}>
          {c || 'All'}</button>)}
      <div className="flex items-center gap-1 surface rounded-xl px-2 ms-auto">
        <input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key==='Enter' && load()}
          placeholder={tr('searchPlaceholder')} className="bg-transparent outline-none text-xs py-1.5 w-36"/>
        <Btn size="sm" variant="ghost" onClick={load}><Search size={14}/></Btn>
      </div>
    </div>
    {!items.length && <Empty icon={<Brain size={30}/>} title={lang==='fa'?'حافظه خالی است':'Memory is empty'}/>}
    <div className="space-y-2">
      {items.map(m => <Card key={m.id} className="p-4 flex items-start gap-3">
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-1.5 mb-1.5">
            <Pill tone="solid">{m.category}</Pill>
            <Pill>importance {m.importance}</Pill>
            {m.conflict && <Pill><AlertTriangle size={11}/> conflict</Pill>}
            <span className="text-[10px] muted ms-auto">{m.updated_at.slice(0,16)}</span>
          </div>
          <div className="text-sm whitespace-pre-wrap">{m.content}</div>
          {m.tags?.length > 0 && <div className="flex gap-1 mt-2">{m.tags.map((t,i)=><Pill key={i}>#{t}</Pill>)}</div>}
        </div>
        <Btn size="sm" variant="ghost" onClick={() => del(`/memory/${m.id}`).then(load)}><Trash2 size={14}/></Btn>
      </Card>)}
    </div>
    <Modal open={open} onClose={() => setOpen(false)} title={lang==='fa'?'افزودن حافظه':'Add Memory'}>
      <div className="space-y-3">
        <Field label="Category"><select className="w-full surface rounded-xl px-3 py-2.5 text-sm" value={form.category}
          onChange={e => setForm({...form, category:e.target.value})}>
          {['working','conversation','long_term','project','execution'].map(c => <option key={c}>{c}</option>)}
        </select></Field>
        <Field label="Content"><Textarea rows={5} value={form.content} onChange={e => setForm({...form, content:e.target.value})}/></Field>
        <Field label="Importance"><Input type="number" step="0.1" min="0" max="1" value={form.importance}
          onChange={e => setForm({...form, importance:Number(e.target.value)})}/></Field>
        <Btn variant="primary" className="w-full" onClick={() => post('/memory', {
          category: form.category, content: form.content, importance: form.importance,
          tags: form.tags.split(',').map(s=>s.trim()).filter(Boolean) })
          .then(() => { setOpen(false); setForm({category:'long_term',content:'',importance:0.5,tags:''}); load(); toast('Saved','ok') })
          .catch(e => toast(e.message,'err'))}>{tr('save')}</Btn>
      </div>
    </Modal>
  </div>
}
