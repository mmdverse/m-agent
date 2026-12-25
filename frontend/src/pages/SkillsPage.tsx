import React, { useEffect, useState } from 'react'
import { Sparkles, Plus, Check, X, Trash2, Play, ShieldCheck } from 'lucide-react'
import { get, post, patch, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Textarea, Modal, Pill, SectionTitle, Empty } from '../components/UI'
import type { SkillItem } from '../types'

export const SkillsPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [skills, setSkills] = useState<SkillItem[]>([])
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ name:'', description:'', instructions:'' })
  const [source, setSource] = useState('')
  const [detail, setDetail] = useState<any>(null)
  const load = () => get('/skills').then(r => setSkills(r.skills || [])).catch(e => toast(e.message,'err'))
  useEffect(() => { load() }, [])
  return <div className="p-4 md:p-8 max-w-5xl mx-auto">
    <SectionTitle title={tr('skills')} subtitle={lang==='fa'?'مهارت‌های معتبرسازی‌شده با بارگذاری پویا بر اساس زمینه':'Validated skills with dynamic metadata-based loading'}
      action={<div className="flex gap-2"><Btn onClick={() => setOpen(true)}><Plus size={15}/>{tr('create')}</Btn>
        <Btn variant="primary" onClick={async () => { if(!source) return; try { await post('/skills/install', { source }); setSource(''); toast('Installed','ok'); load() } catch(e:any){ toast(e.message,'err') } }}>
          {tr('install')}</Btn></div>}/>
    <div className="mb-4"><Input dir="ltr" value={source} onChange={e => setSource(e.target.value)}
      placeholder={lang==='fa'?'مسیر پوشه یا ZIP در workspace برای نصب':'Skill folder or ZIP path in workspace to install'}/></div>
    {!skills.length && <Empty icon={<Sparkles size={30}/>} title={lang==='fa'?'مهارتی نصب نشده است':'No skills installed'}/>}
    <div className="grid md:grid-cols-2 gap-4">
      {skills.map(s => <Card key={s.id} className="p-5 space-y-3">
        <div className="flex items-start justify-between gap-2">
          <div><h3 className="font-medium">{s.name}</h3><p className="text-xs muted mt-1">{s.description}</p></div>
          <Pill tone={s.validated ? 'solid':'neutral'}>{s.validated ? <ShieldCheck size={11}/> : <X size={11}/>} {s.status}</Pill>
        </div>
        <div className="text-[11px] muted">{s.files.length} files · {s.id}</div>
        <div className="flex flex-wrap gap-1.5">
          <Btn size="sm" onClick={() => get(`/skills/${s.id}`).then(setDetail)}>skill.md</Btn>
          <Btn size="sm" variant="ghost" onClick={() => post(`/skills/${s.id}/test`).then(r => toast(r.valid ? 'Validation passed' : r.errors.join(', '), r.valid?'ok':'err'))}>{tr('validate')}</Btn>
          <Btn size="sm" variant="ghost" onClick={() => patch(`/skills/${s.id}`, { enabled: !s.enabled }).then(load)}>{s.enabled ? tr('disable') : tr('enable')}</Btn>
          <Btn size="sm" variant="ghost" onClick={() => del(`/skills/${s.id}`).then(load)}><Trash2 size={14}/></Btn>
        </div>
      </Card>)}
    </div>
    <Modal open={open} onClose={() => setOpen(false)} title={lang==='fa'?'ساخت مهارت':'Create Skill'}>
      <div className="space-y-3">
        <Field label={tr('name')}><Input value={form.name} onChange={e => setForm({...form, name:e.target.value})}/></Field>
        <Field label="Description"><Input value={form.description} onChange={e => setForm({...form, description:e.target.value})}/></Field>
        <Field label="skill.md instructions"><Textarea rows={8} value={form.instructions} onChange={e => setForm({...form, instructions:e.target.value})}/></Field>
        <Btn variant="primary" className="w-full" onClick={() => post('/skills', form).then(() => { setOpen(false); setForm({name:'',description:'',instructions:''}); load(); toast('Created & validated','ok') }).catch(e=>toast(e.message,'err'))}>{tr('create')}</Btn>
      </div>
    </Modal>
    <Modal open={!!detail} onClose={() => setDetail(null)} title={detail?.name || ''} wide>
      <pre className="surface rounded-xl p-4 text-xs whitespace-pre-wrap max-h-[65vh] overflow-auto">{detail?.instructions}</pre>
    </Modal>
  </div>
}
