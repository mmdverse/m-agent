import React, { useEffect, useState } from 'react'
import { FolderKanban, Plus, Trash2, FolderOpen } from 'lucide-react'
import { get, post, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Modal, Pill, SectionTitle, Empty } from '../components/UI'
import type { Project } from '../types'

export const ProjectsPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [projects, setProjects] = useState<Project[]>([])
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ name: '', description: '' })
  const load = () => get('/projects').then(r => setProjects(r.projects || [])).catch(e => toast(e.message,'err'))
  useEffect(() => { load() }, [])
  return <div className="p-4 md:p-8 max-w-6xl mx-auto">
    <SectionTitle title={tr('projects')} subtitle={lang==='fa'?'پروژه‌های مستقل با فایل، حافظه، گفتگو و گزارش جدا':'Isolated projects with their own files, memory, conversations and tasks'}
      action={<Btn variant="primary" onClick={() => setOpen(true)}><Plus size={16}/>{tr('create')}</Btn>}/>
    {!projects.length && <Empty icon={<FolderKanban size={30}/>} title={lang==='fa'?'هنوز پروژه‌ای نیست':'No projects yet'}/>}
    <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
      {projects.map(p => <Card key={p.id} className="p-5 space-y-3">
        <div className="flex items-center justify-between"><div className="flex items-center gap-2"><FolderOpen size={17}/><h3 className="font-medium">{p.name}</h3></div>
          <Btn size="sm" variant="ghost" onClick={() => del(`/projects/${p.id}`).then(load)}><Trash2 size={14}/></Btn></div>
        <p className="text-xs muted">{p.description || '—'}</p>
        <div className="flex flex-wrap gap-1.5">
          <Pill>{p.file_count} files</Pill><Pill>{p.memory_count} memories</Pill>
          <Pill>{p.conversation_count} chats</Pill><Pill>{p.task_count} tasks</Pill>
        </div>
        <div className="text-[11px] muted" dir="ltr">{p.root_path}</div>
      </Card>)}
    </div>
    <Modal open={open} onClose={() => setOpen(false)} title={lang==='fa'?'پروژه جدید':'New Project'}>
      <div className="space-y-3">
        <Field label={tr('name')}><Input value={form.name} onChange={e => setForm({...form, name:e.target.value})}/></Field>
        <Field label="Description"><Input value={form.description} onChange={e => setForm({...form, description:e.target.value})}/></Field>
        <Btn variant="primary" className="w-full" onClick={async () => {
          try { await post('/projects', form); setOpen(false); setForm({name:'',description:''}); load(); toast('Created','ok') }
          catch (e:any) { toast(e.message,'err') }
        }}>{tr('create')}</Btn>
      </div>
    </Modal>
  </div>
}
