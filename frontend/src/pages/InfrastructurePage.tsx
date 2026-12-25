import React, { useCallback, useEffect, useState } from 'react'
import { Server, GitBranch, Rocket, KeyRound, RefreshCw, Play } from 'lucide-react'
import { get, post, del } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Pill, SectionTitle, Textarea } from '../components/UI'

type Tab = 'ssh' | 'github' | 'deploy' | 'connections'
export const InfrastructurePage: React.FC = () => {
  const { lang, toast } = useApp()
  const [tab, setTab] = useState<Tab>('ssh')
  const [sessions, setSessions] = useState<any[]>([])
  const [conns, setConns] = useState<any[]>([])
  const [deploys, setDeploys] = useState<any[]>([])
  const [detected, setDetected] = useState<any>(null)
  const [history, setHistory] = useState<any[]>([])
  const [out, setOut] = useState<any>(null)
  const [sid, setSid] = useState('')
  const [host, setHost] = useState('')
  const [user, setUser] = useState('root')
  const [port, setPort] = useState(22)
  const [passwordRef, setPasswordRef] = useState('')
  const [keyRef, setKeyRef] = useState('')
  const [savedId, setSavedId] = useState('')
  const [cmd, setCmd] = useState('uname -a && uptime')
  const [project, setProject] = useState('projects')
  const [cwd, setCwd] = useState('projects')
  const [msg, setMsg] = useState('m-agent update')
  const [tokenRef, setTokenRef] = useState('')
  const [healthUrl, setHealthUrl] = useState('')
  const [remoteBase, setRemoteBase] = useState('/srv/m-agent')

  const load = useCallback(async () => {
    try {
      const [s, c, d] = await Promise.all([get('/ssh/sessions'), get('/connections'), get('/deploy')])
      setSessions(s.sessions || []); setConns(c.connections || []); setDeploys(d.deployments || [])
      if (!sid && s.sessions?.length) setSid(s.sessions[0].session_id)
    } catch (e: any) { toast(e.message, 'err') }
  }, [sid, toast])
  useEffect(() => { load() }, [load])
  const run = async (fn: () => Promise<any>) => {
    try { const r = await fn(); setOut(r); toast(lang === 'fa' ? 'اجرا شد' : 'Executed', 'ok'); load() }
    catch (e: any) { setOut({ error: e.message }); toast(e.message, 'err') }
  }

  const tabs: {k: Tab, icon: React.ReactNode, label: string}[] = [
    {k:'ssh', icon:<Server size={15}/>, label:'SSH'},
    {k:'github', icon:<GitBranch size={15}/>, label:'Git / GitHub'},
    {k:'deploy', icon:<Rocket size={15}/>, label:lang === 'fa' ? 'استقرار' : 'Deploy'},
    {k:'connections', icon:<KeyRound size={15}/>, label:lang === 'fa' ? 'اتصالات ذخیره‌شده' : 'Saved Connections'},
  ]

  return <div className="h-full overflow-y-auto px-4 md:px-8 py-6">
    <div className="max-w-6xl mx-auto space-y-5">
      <SectionTitle title={lang === 'fa' ? 'زیرساخت و استقرار' : 'Infrastructure & Deployment'}
        subtitle={lang === 'fa' ? 'اسرید از طریق گفتگو وارد شده و تنها با مرجع مبهم (ref) به ابزارها می‌رسد؛ مقدار آن هرگز در رابط کاربری نمایش داده نمی‌شود.' : 'Credentials enter via chat and reach tools only as opaque refs; raw values never appear in this UI.'}
        action={<Btn variant="subtle" onClick={load}><RefreshCw size={15}/></Btn>}/>
      <div className="flex flex-wrap gap-2">{tabs.map(t => <Btn key={t.k} variant={tab === t.k ? 'primary' : 'subtle'} size="sm" onClick={() => setTab(t.k)}>{t.icon}{t.label}</Btn>)}</div>

      {tab === 'ssh' && <div className="grid lg:grid-cols-2 gap-4">
        <Card className="p-5 space-y-3">
          <div className="text-sm font-medium">{lang === 'fa' ? 'اتصال SSH' : 'SSH Connect'}</div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            <Field label="Host"><Input value={host} onChange={e => setHost(e.target.value)} placeholder="192.168.1.10"/></Field>
            <Field label="Username"><Input value={user} onChange={e => setUser(e.target.value)}/></Field>
            <Field label="Port"><Input type="number" value={port} onChange={e => setPort(Number(e.target.value))}/></Field>
          </div>
          <Field label="password_ref / key_ref" hint={lang === 'fa' ? 'مرجع مبهم از گفتگو، مثلاً ref:cred::run-...::ssh_password' : 'Opaque ref from chat, e.g. ref:cred::run-...::ssh_password'}>
            <Input value={passwordRef || keyRef} onChange={e => { setPasswordRef(e.target.value); setKeyRef('') }} placeholder="ref:cred::..."/>
          </Field>
          <Field label={lang === 'fa' ? 'اتصال ذخیره‌شده (اختیاری)' : 'Saved connection (optional)'}>
            <select value={savedId} onChange={e => setSavedId(e.target.value)} className="w-full surface rounded-xl px-3 py-2.5 text-sm outline-none">
              <option value="">—</option>{conns.filter(c => c.kind === 'ssh').map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </Field>
          <Btn variant="primary" onClick={() => run(() => post('/ssh/connect', { host, username: user, port, password_ref: passwordRef, key_ref: keyRef, saved_connection_id: savedId || null }))}>
            {lang === 'fa' ? 'اتصال' : 'Connect'}
          </Btn>
          <div className="space-y-1 pt-2">{sessions.map(s => <div key={s.session_id} className="surface rounded-xl p-2.5 text-xs flex items-center gap-2">
            <Pill tone="solid">{s.status}</Pill><span className="flex-1 truncate">{s.username}@{s.host}:{s.port}</span>
            <button className="muted" onClick={() => setSid(s.session_id)}>{s.session_id.slice(0, 12)}</button>
            <button className="muted" onClick={() => run(() => post('/ssh/disconnect', { session_id: s.session_id }))}>✕</button>
          </div>)}</div>
        </Card>
        <Card className="p-5 space-y-3">
          <div className="text-sm font-medium">{lang === 'fa' ? 'ترمینال از راه دور' : 'Remote Terminal'}</div>
          <Field label="session_id"><Input value={sid} onChange={e => setSid(e.target.value)} placeholder="ssh-..."/></Field>
          <Field label={lang === 'fa' ? 'دستور لینوکس' : 'Linux command'}><Textarea rows={3} value={cmd} onChange={e => setCmd(e.target.value)}/></Field>
          <div className="flex gap-2 flex-wrap">
            <Btn variant="primary" onClick={() => run(() => post('/ssh/exec', { session_id: sid || null, command: cmd }))}><Play size={14}/>{lang === 'fa' ? 'اجرا' : 'Run'}</Btn>
            <Btn onClick={() => run(() => get(`/ssh/system${sid ? `?session_id=${encodeURIComponent(sid)}` : ''}`))}>{lang === 'fa' ? 'CPU / RAM / Disk' : 'System Info'}</Btn>
            <Btn onClick={() => run(() => get(`/ssh/processes${sid ? `?session_id=${encodeURIComponent(sid)}` : ''}`))}>Processes</Btn>
            <Btn onClick={() => run(() => get('/ssh/history'))}>{lang === 'fa' ? 'تاریخچه' : 'History'}</Btn>
          </div>
          <Field label={lang === 'fa' ? 'انتقال فایل SFTP' : 'SFTP Transfer'} hint="local_path ↔ remote_path">
            <div className="flex gap-2"><Input placeholder="workspace/uploads/file.txt" id="sftp-local"/>
              <Input placeholder="/tmp/remote.txt" id="sftp-remote"/></div>
          </Field>
          <div className="flex gap-2">
            <Btn onClick={() => run(() => post('/ssh/upload', { session_id: sid || null,
              local_path: (document.getElementById('sftp-local') as HTMLInputElement)?.value || '',
              remote_path: (document.getElementById('sftp-remote') as HTMLInputElement)?.value || '' }))}>Upload ↑</Btn>
            <Btn onClick={() => run(() => post('/ssh/download', { session_id: sid || null,
              local_path: (document.getElementById('sftp-local') as HTMLInputElement)?.value || '',
              remote_path: (document.getElementById('sftp-remote') as HTMLInputElement)?.value || '' }))}>Download ↓</Btn>
          </div>
        </Card>
      </div>}

      {tab === 'github' && <Card className="p-5 space-y-3">
        <div className="text-sm font-medium">Git / GitHub</div>
        <div className="grid md:grid-cols-3 gap-2">
          <Field label="cwd"><Input value={cwd} onChange={e => setCwd(e.target.value)}/></Field>
          <Field label="token_ref"><Input value={tokenRef} onChange={e => setTokenRef(e.target.value)} placeholder="ref:cred::...::github_token"/></Field>
          <Field label={lang === 'fa' ? 'پیام کامیت' : 'Commit message'}><Input value={msg} onChange={e => setMsg(e.target.value)}/></Field>
        </div>
        <div className="flex flex-wrap gap-2">
          <Btn onClick={() => run(() => get(`/git/status?cwd=${encodeURIComponent(cwd)}`))}>git status</Btn>
          <Btn onClick={() => run(() => get(`/git/scan-secrets?cwd=${encodeURIComponent(cwd)}`))}>{lang === 'fa' ? 'اسکن اسرار' : 'Secret Scan'}</Btn>
          <Btn onClick={() => run(() => post('/git/commit', { cwd, message: msg }))}>git commit</Btn>
          <Btn variant="primary" onClick={() => run(() => post('/git/push', { cwd, token_ref: tokenRef }))}>git push</Btn>
          <Btn onClick={() => run(() => post('/github/whoami', { token_ref: tokenRef }))}>GitHub whoami</Btn>
          <Btn onClick={() => run(() => get(`/github/repos?token_ref=${encodeURIComponent(tokenRef)}`))}>{lang === 'fa' ? 'ریپوزیتوری‌ها' : 'Repos'}</Btn>
        </div>
      </Card>}

      {tab === 'deploy' && <div className="grid lg:grid-cols-2 gap-4">
        <Card className="p-5 space-y-3">
          <div className="text-sm font-medium">{lang === 'fa' ? 'استقرار خودمختار' : 'Autonomous Deployment'}</div>
          <Field label={lang === 'fa' ? 'مسیر پروژه' : 'Project path'}><Input value={project} onChange={e => setProject(e.target.value)}/></Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="remote_base"><Input value={remoteBase} onChange={e => setRemoteBase(e.target.value)}/></Field>
            <Field label="health_url"><Input value={healthUrl} onChange={e => setHealthUrl(e.target.value)} placeholder="http://..."/></Field>
          </div>
          <div className="flex flex-wrap gap-2">
            <Btn onClick={() => run(() => get(`/deploy/detect?path=${encodeURIComponent(project)}`))}>{lang === 'fa' ? 'تشخیص پروژه' : 'Detect'}</Btn>
            <Btn variant="primary" onClick={() => run(() => post('/deploy', { project_path: project, ssh_session_id: sid || null, remote_base: remoteBase, health_url: healthUrl }))}>
              {lang === 'fa' ? 'دیپلوی' : 'Deploy'}
            </Btn>
          </div>
          <div className="space-y-1">{deploys.slice(0, 8).map(d => <div key={d.id} className="surface rounded-xl p-2.5 text-xs flex items-center gap-2">
            <Pill tone={d.status === 'completed' ? 'solid' : 'neutral'}>{d.status}</Pill>
            <span className="flex-1 truncate">{d.framework} · {d.project_path}</span>
            <Btn size="sm" onClick={() => run(() => post(`/deploy/${d.id}/rollback`, { ssh_session_id: sid || null, health_url: healthUrl }))}>{lang === 'fa' ? 'بازگشت' : 'Rollback'}</Btn>
          </div>)}</div>
        </Card>
        <Card className="p-5"><div className="text-sm font-medium mb-2">{lang === 'fa' ? 'نتیجه اجرا' : 'Execution Output'}</div>
          <pre className="surface rounded-xl p-3 text-[11px] overflow-auto max-h-96 whitespace-pre-wrap">{JSON.stringify(out || detected || {}, null, 2)}</pre></Card>
      </div>}

      {tab === 'connections' && <Card className="p-5 space-y-3">
        <div className="text-sm font-medium">{lang === 'fa' ? 'اتصالات ذخیره‌شده دائمی' : 'Permanently Saved Connections'}</div>
        <p className="text-xs muted">{lang === 'fa' ? 'تنها در صورت درخواست صریح («ذخیره دائمی») ایجاد می‌شوند؛ اسرار به‌صورت مبهم‌شده در بک‌اند نگهداری و هرگز در پاسخ API بازگردانده نمی‌شوند.' : 'Created only on explicit user request; secrets are obfuscated server-side and never returned by the API.'}</p>
        {conns.length === 0 && <div className="text-xs muted">{lang === 'fa' ? 'هیچ اتصال دائمی وجود ندارد' : 'No saved connections'}</div>}
        {conns.map(c => <div key={c.id} className="surface rounded-xl p-3 flex items-center gap-2 text-xs">
          <Pill>{c.kind}</Pill><span className="flex-1 truncate">{c.name} · {c.host || c.username || ''}</span>
          <button className="muted" onClick={async () => { await del(`/connections/${c.id}`); load() }}>✕</button>
        </div>)}
      </Card>}

      {tab !== 'deploy' && <Card className="p-5"><div className="text-sm font-medium mb-2">{lang === 'fa' ? 'نتیجه اجرا' : 'Execution Output'}</div>
        <pre className="surface rounded-xl p-3 text-[11px] overflow-auto max-h-96 whitespace-pre-wrap">{JSON.stringify(out || {}, null, 2)}</pre></Card>}
    </div>
  </div>
}
