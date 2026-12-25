import React, { useEffect, useState } from 'react'
import { Network, Plus, PlugZap, Unplug, Trash2, ChevronDown } from 'lucide-react'
import { get, post, patch, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Modal, Pill, SectionTitle, Empty } from '../components/UI'
import type { MCPServer } from '../types'

export const MCPPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [servers, setServers] = useState<MCPServer[]>([])
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ name:'', transport:'stdio', command:'', args:'', url:'', env:'' })
  const load = () => get('/mcp').then(r => setServers(r.servers || [])).catch(e => toast(e.message,'err'))
  useEffect(() => { load() }, [])
  const create = async () => {
    let env: Record<string,string> = {}
    try { env = form.env ? JSON.parse(form.env) : {} } catch { return toast('Env must be JSON','err') }
    try { await post('/mcp', { name: form.name, transport: form.transport, command: form.command,
      args: form.args.split(' ').filter(Boolean), url: form.url, env }); setOpen(false); load(); toast('Added','ok') }
    catch (e:any) { toast(e.message,'err') }
  }
  return <div className="p-4 md:p-8 max-w-5xl mx-auto">
    <SectionTitle title="MCP" subtitle={lang==='fa'?'اتصال واقعی STDIO و Streamable HTTP · کشف پویای ابزارها':'Real STDIO & Streamable HTTP · dynamic tool discovery'}
      action={<Btn variant="primary" onClick={() => setOpen(true)}><Plus size={16}/>{lang==='fa'?'افزودن سرور':'Add Server'}</Btn>}/>
    {!servers.length && <Empty icon={<Network size={30}/>} title={lang==='fa'?'سرور MCP‌ای نیست':'No MCP servers configured'}/>}
    <div className="space-y-4">
      {servers.map(s => <Card key={s.id} className="p-5 space-y-3">
        <div className="flex items-start justify-between gap-2">
          <div><div className="flex items-center gap-2"><h3 className="font-medium">{s.name}</h3><Pill>{s.status}</Pill><Pill>{s.transport}</Pill></div>
            <div className="text-xs muted mt-1" dir="ltr">{s.transport==='stdio' ? `${s.command} ${s.args.join(' ')}` : s.url}</div></div>
          <div className="flex gap-1">
            <Btn size="sm" onClick={() => post(`/mcp/${s.id}/connect`).then(r => { toast(r.status==='connected' ? `${r.tools.length} tools` : (r.last_error||'Failed'), r.status==='connected'?'ok':'err'); load() }).catch(e=>toast(e.message,'err'))}><PlugZap size={14}/>{tr('connect')}</Btn>
            <Btn size="sm" variant="ghost" onClick={() => post(`/mcp/${s.id}/disconnect`).then(load)}><Unplug size={14}/></Btn>
            <Btn size="sm" variant="ghost" onClick={() => del(`/mcp/${s.id}`).then(load)}><Trash2 size={14}/></Btn>
          </div>
        </div>
        {s.last_error && <div className="text-xs surface rounded-xl p-2.5">{s.last_error}</div>}
        {s.tools.length > 0 && <div className="space-y-1.5">
          <div className="tracking-lux muted">{tr('tools')} ({s.tools.length})</div>
          {s.tools.map(t => <div key={t.id} className="surface rounded-xl px-3 py-2 flex items-center gap-2 text-xs">
            <input type="checkbox" checked={t.enabled} onChange={e => patch(`/mcp/${s.id}`, { tools: { [t.id]: e.target.checked } }).then(load)}/>
            <span className="font-medium flex-1 truncate">{t.name}</span><Pill>{t.permission}</Pill>
          </div>)}
        </div>}
      </Card>)}
    </div>
    <Modal open={open} onClose={() => setOpen(false)} title={lang==='fa'?'افزودن سرور MCP':'Add MCP Server'}>
      <div className="space-y-3">
        <Field label={tr('name')}><Input value={form.name} onChange={e => setForm({...form, name:e.target.value})}/></Field>
        <Field label="Transport"><select className="w-full surface rounded-xl px-3 py-2.5 text-sm" value={form.transport}
          onChange={e => setForm({...form, transport:e.target.value})}>
          <option value="stdio">STDIO</option><option value="streamable_http">Streamable HTTP</option>
        </select></Field>
        {form.transport === 'stdio' ? <>
          <Field label="Command"><Input dir="ltr" value={form.command} onChange={e => setForm({...form, command:e.target.value})} placeholder="python3"/></Field>
          <Field label="Arguments"><Input dir="ltr" value={form.args} onChange={e => setForm({...form, args:e.target.value})} placeholder="-m my_mcp_server"/></Field>
          <Field label="Env (JSON, optional)"><Input dir="ltr" value={form.env} onChange={e => setForm({...form, env:e.target.value})} placeholder='{"KEY":"value"}'/></Field>
        </> : <Field label="URL"><Input dir="ltr" value={form.url} onChange={e => setForm({...form, url:e.target.value})} placeholder="http://127.0.0.1:9000/mcp"/></Field>}
        <Btn variant="primary" className="w-full" onClick={create}>{tr('save')}</Btn>
      </div>
    </Modal>
  </div>
}
