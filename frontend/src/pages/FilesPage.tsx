import React, { useEffect, useRef, useState } from 'react'
import { Folder, FileText, ArrowUp, Plus, Trash2, Download, Search, Upload, FileDown, Archive } from 'lucide-react'
import { get, post, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Textarea, Modal, SectionTitle } from '../components/UI'
import type { FileItem } from '../types'

export const FilesPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [path, setPath] = useState('')
  const [files, setFiles] = useState<FileItem[]>([])
  const [selected, setSelected] = useState<FileItem | null>(null)
  const [content, setContent] = useState('')
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<FileItem[]>([])
  const [newOpen, setNewOpen] = useState(false)
  const [newPath, setNewPath] = useState('')
  const [genOpen, setGenOpen] = useState(false)
  const [gen, setGen] = useState({ kind: 'docx', filename: 'outputs/report.docx', content: '', title: 'Report' })
  const fileRef = useRef<HTMLInputElement>(null)

  const refresh = () => get(`/files?path=${encodeURIComponent(path)}`).then(r => setFiles(r.files || [])).catch(e => toast(e.message,'err'))
  useEffect(() => { refresh() }, [path])

  const open = async (f: FileItem) => {
    if (f.kind === 'directory') { setPath(f.path); return }
    setSelected(f)
    const r = await get(`/files/read?path=${encodeURIComponent(f.path)}`).catch(e => { toast(e.message,'err'); return null })
    if (r) setContent(r.content ?? r.extracted ?? `[Binary · ${r.size || 0} bytes]`)
  }
  const upload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]; if (!f) return
    const fd = new FormData(); fd.append('file', f)
    try { const r = await fetch('/api/files/upload', { method:'POST', body: fd }).then(r => r.json());
      toast(r.path ? `${r.path} ✓` : (r.detail || 'Failed'), r.path ? 'ok' : 'err'); refresh() }
    catch (err:any) { toast(err.message,'err') }
    e.target.value = ''
  }
  const search = async () => { if (!q.trim()) return setHits([]); const r = await get(`/files/search?q=${encodeURIComponent(q)}`); setHits(r.files || []) }

  return <div className="p-4 md:p-8 max-w-6xl mx-auto">
    <SectionTitle title={tr('files')} subtitle={lang==='fa'?'مدیریت فایل‌های Workspace · بارگذاری، پیش‌نمایش، فشرده‌سازی و ساخت سند':'Workspace file manager · upload, preview, archive & document generation'}
      action={<div className="flex gap-2">
        <Btn onClick={() => setGenOpen(true)}><FileDown size={15}/>{lang==='fa'?'ساخت سند':'Generate'}</Btn>
        <Btn onClick={() => fileRef.current?.click()}><Upload size={15}/>{tr('upload')}</Btn>
        <Btn variant="primary" onClick={() => setNewOpen(true)}><Plus size={15}/>{tr('create')}</Btn>
      </div>}/>
    <input ref={fileRef} type="file" className="hidden" onChange={upload}/>

    <div className="flex flex-wrap gap-2 mb-4">
      <Btn size="sm" variant="ghost" onClick={() => setPath(path.split('/').slice(0,-1).join('/'))}><ArrowUp size={14}/> Up</Btn>
      <div className="flex-1 surface rounded-xl px-3 py-1.5 text-xs flex items-center" dir="ltr">workspace/{path}</div>
      <div className="flex items-center gap-1 surface rounded-xl px-2">
        <input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key==='Enter' && search()}
          placeholder={tr('searchPlaceholder')} className="bg-transparent outline-none text-xs py-1.5 w-24 sm:w-32 md:w-48 min-w-0"/>
        <Btn size="sm" variant="ghost" onClick={search}><Search size={14}/></Btn>
      </div>
    </div>

    {hits.length > 0 ? <Card className="divide-y hairline">
      {hits.map(f => <div key={f.path} className="flex items-center justify-between px-4 py-2.5 text-sm">
        <button onClick={() => { setHits([]); open(f) }} className="flex items-center gap-2 truncate"><FileText size={15}/>{f.path}</button>
        <span className="text-xs muted">{f.size} B</span>
      </div>)}
    </Card> : <Card className="divide-y hairline">
      {files.map(f => <div key={f.path} className="flex items-center justify-between px-4 py-2.5 gap-2">
        <button onClick={() => open(f)} className="flex items-center gap-2.5 text-sm min-w-0 flex-1 text-start">
          {f.kind === 'directory' ? <Folder size={16} className="muted shrink-0"/> : <FileText size={16} className="muted shrink-0"/>}
          <span className="truncate">{f.name}</span>
        </button>
        <span className="text-[11px] muted hidden sm:block">{f.size} B</span>
        <a href={`/api/files/download?path=${encodeURIComponent(f.path)}`} className="p-1.5 muted hover:opacity-70"><Download size={14}/></a>
        <Btn size="sm" variant="ghost" onClick={() => del(`/files?path=${encodeURIComponent(f.path)}`).then(refresh)}><Trash2 size={14}/></Btn>
      </div>)}
      {!files.length && <div className="p-8 text-center text-sm muted">Empty directory</div>}
    </Card>}

    <Modal open={!!selected} onClose={() => setSelected(null)} title={selected?.path || ''} wide>
      <pre className="whitespace-pre-wrap text-xs surface rounded-xl p-4 max-h-[65vh] overflow-auto">{content}</pre>
      <div className="flex justify-end gap-2 mt-3">
        {selected?.previewable && <Btn variant="primary" onClick={() => post('/files/write', { path: selected.path, content }).then(() => { toast('Saved','ok'); setSelected(null) })}>{tr('save')}</Btn>}
      </div>
    </Modal>

    <Modal open={newOpen} onClose={() => setNewOpen(false)} title={tr('create')}>
      <div className="space-y-3">
        <Field label="Path"><Input dir="ltr" value={newPath} onChange={e => setNewPath(e.target.value)} placeholder="outputs/note.md"/></Field>
        <Btn variant="primary" className="w-full" onClick={() => post('/files/write', { path: newPath, content: '' })
          .then(() => { setNewOpen(false); setNewPath(''); refresh(); toast('Created','ok') })
          .catch(e => toast(e.message,'err'))}>{tr('create')}</Btn>
      </div>
    </Modal>

    <Modal open={genOpen} onClose={() => setGenOpen(false)} title={lang==='fa'?'ساخت سند واقعی':'Generate Document'}>
      <div className="space-y-3">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <Field label="Format"><select className="surface rounded-xl px-3 py-2.5 text-sm" value={gen.kind}
            onChange={e => setGen({...gen, kind:e.target.value, filename: gen.filename.replace(/\.[^.]+$/, '.'+e.target.value)})}>
            {['docx','xlsx','pdf','md','txt','zip'].map(k => <option key={k}>{k}</option>)}
          </select></Field>
          <Field label="Title"><Input value={gen.title} onChange={e => setGen({...gen, title:e.target.value})}/></Field>
        </div>
        <Field label="Filename"><Input dir="ltr" value={gen.filename} onChange={e => setGen({...gen, filename:e.target.value})}/></Field>
        <Field label="Content"><Textarea rows={6} value={gen.content} onChange={e => setGen({...gen, content:e.target.value})}/></Field>
        <Btn variant="primary" className="w-full" onClick={() => post('/files/generate', gen)
          .then(r => { toast(`${r.path} ✓`,'ok'); setGenOpen(false); refresh() })
          .catch(e => toast(e.message,'err'))}>{tr('create')}</Btn>
      </div>
    </Modal>
  </div>
}
