import React, { useEffect, useState } from 'react'
import { Settings as SettingsIcon, Activity, Database, Shield, Wrench, HardDrive, RefreshCw, Download, Trash2 } from 'lucide-react'
import { get, put, post } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Pill, SectionTitle } from '../components/UI'
import type { ToolSpec } from '../types'

const tabs = ['general','tools','permissions','browser','memory','system']

export const SettingsPage: React.FC = () => {
  const { tr, lang, theme, setTheme, lang: curLang, setLang, settings, reloadSettings, toast } = useApp()
  const [tab, setTab] = useState('general')
  const [tools, setTools] = useState<ToolSpec[]>([])
  const [health, setHealth] = useState<any>(null)
  const [logs, setLogs] = useState<any[]>([])
  const [disk, setDisk] = useState<any>(null)
  // factory reset: what would be destroyed, and the typed confirmation
  const [resetInfo, setResetInfo] = useState<any>(null)
  const [resetWord, setResetWord] = useState('')
  const [resetting, setResetting] = useState(false)
  const [resetResult, setResetResult] = useState<any>(null)
  const load = () => {
    get('/tools').then(r => setTools(r.tools || [])).catch(() => {})
    get('/system/health').then(setHealth).catch(() => {})
    get('/system/logs?limit=80').then(r => setLogs(r.logs || [])).catch(() => {})
    get('/system/disk').then(setDisk).catch(() => {})
    get('/system/factory-reset').then(setResetInfo).catch(() => {})
  }
  useEffect(() => { load() }, [tab])

  const runFactoryReset = async (force: boolean) => {
    if (resetWord.trim().toUpperCase() !== 'RESET') return
    setResetting(true)
    try {
      const r = await post('/system/factory-reset', { confirm: 'RESET', force })
      setResetResult(r)
      setResetInfo(r.after)
      setResetWord('')
      toast(lang === 'fa' ? 'ریست کامل انجام شد؛ برنامه بازبارگذاری می‌شود' : 'Factory reset done — reloading', 'ok')
      setTimeout(() => window.location.reload(), 1800)
    } catch (e: any) {
      const busy = String(e?.message || '').includes('runs in flight')
      if (!force && busy) {
        if (window.confirm(lang === 'fa'
          ? 'یک اجرا در جریان است. متوقفش کنم و ریست را انجام بدهم؟'
          : 'A run is in flight. Stop it and reset anyway?')) {
          return void runFactoryReset(true)
        }
      } else {
        toast(e.message, 'err')
      }
    } finally {
      setResetting(false)
    }
  }

  const update = (k: string, v: any) => put('/settings', { values: { [k]: v } }).then(() => { reloadSettings(); toast('Saved','ok') }).catch(e => toast(e.message,'err'))

  return <div className="p-4 md:p-8 max-w-6xl mx-auto">
    <SectionTitle title={tr('settings')} subtitle={lang==='fa'?'تنظیمات کامل فضای کاری محلی':'Complete local workspace configuration'}/>
    <div className="flex gap-1.5 overflow-x-auto no-scrollbar pb-3 mb-5 -mx-1 px-1">
      {tabs.map(t => <button key={t} onClick={() => setTab(t)}
        className={`px-3.5 py-2 rounded-xl text-xs capitalize shrink-0 transition ${tab===t ? 'bg-ink text-porcelain dark:bg-ivory dark:text-obsidian' : 'surface muted'}`}>{t}</button>)}
    </div>

    {tab === 'general' && <div className="grid md:grid-cols-2 gap-4">
      <Card className="p-5 space-y-4">
        <div className="tracking-lux muted">Appearance & Language</div>
        <Field label={tr('theme')}><div className="flex gap-2">
          {(['dark','light','system'] as const).map(m => <Btn key={m} size="sm" variant={theme===m?'primary':'subtle'} onClick={() => setTheme(m)}>{tr(m)}</Btn>)}
        </div></Field>
        <Field label={tr('language')}><div className="flex gap-2">
          <Btn size="sm" variant={curLang==='fa'?'primary':'subtle'} onClick={() => setLang('fa')}>فارسی (RTL)</Btn>
          <Btn size="sm" variant={curLang==='en'?'primary':'subtle'} onClick={() => setLang('en')}>English (LTR)</Btn>
        </div></Field>
      </Card>
      <Card className="p-5 space-y-3">
        <div className="tracking-lux muted">Runtime</div>
        <Field label={tr('autonomy')}><div className="flex gap-2">
          {['FULL','BALANCED','CONFIRM'].map(a => <Btn key={a} size="sm" variant={(settings.autonomy||'FULL')===a?'primary':'subtle'} onClick={() => update('autonomy', a)}>{a}</Btn>)}
        </div></Field>
        <div className="text-xs muted">Default address: http://127.0.0.1:{settings.port || 8765} · Host: {settings.host || '127.0.0.1'}</div>
        <div className="text-xs muted">SearXNG: {settings.searxng_url || 'not configured'}</div>
      </Card>
    </div>}

    {tab === 'tools' && <Card className="p-4">
      <div className="flex items-center justify-between mb-3"><span className="tracking-lux muted"><Wrench size={12} className="inline"/> {tr('tools')} · {tools.length}</span>
        <span className="text-xs muted">{tools.filter(t=>t.enabled).length} enabled</span></div>
      <div className="grid sm:grid-cols-2 gap-2 max-h-[65vh] overflow-auto">
        {tools.map(t => <div key={t.id} className="surface rounded-xl px-3 py-2 text-xs flex items-start gap-2">
          <input type="checkbox" checked={t.enabled} onChange={e => put(`/tools/${t.id}?enabled=${e.target.checked}`).then(load)} className="mt-0.5"/>
          <div className="min-w-0 flex-1"><div className="font-medium truncate">{t.name}</div>
            <div className="muted line-clamp-1">{t.description}</div>
            <div className="flex gap-1 mt-1"><Pill>{t.category}</Pill><Pill>{t.permission}</Pill></div></div>
        </div>)}
      </div>
    </Card>}

    {tab === 'permissions' && <Card className="p-5 space-y-3">
      <div className="tracking-lux muted flex items-center gap-1"><Shield size={12}/> Permission Categories</div>
      {Object.entries(settings.permissions || {}).map(([k, v]: [string, any]) =>
        <div key={k} className="flex items-center justify-between surface rounded-xl px-3 py-2.5 text-xs">
          <span>{k}</span>
          <button onClick={() => put('/settings', { values: { permissions: { ...settings.permissions, [k]: !v } } }).then(() => { reloadSettings(); toast('Saved','ok') })}
            className={`px-2.5 py-1 rounded-lg ${v ? 'bg-ink text-porcelain dark:bg-ivory dark:text-obsidian' : 'surface-2 muted'}`}>{v ? 'ALLOW' : 'DENY'}</button>
        </div>)}
      <p className="text-[11px] muted">{lang==='fa'?'دسترسی خودمختار کامل برای عملیات معمول Workspace؛ عملیات مخرب نیاز به مجوز صریح دارد.':'Full autonomy for ordinary workspace operations; destructive actions require explicit authorization.'}</p>
    </Card>}

    {tab === 'browser' && <div className="grid md:grid-cols-2 gap-4">
      <Card className="p-5 space-y-2">
        <div className="tracking-lux muted">Browser Adapter</div>
        <div className="text-sm">{health?.browser?.mode}</div>
        <div className="text-xs muted">{health?.browser?.playwright_reason}</div>
        <div className="flex flex-wrap gap-1.5 pt-2">{Object.entries(health?.browser?.features || {}).map(([k,v]) =>
          <Pill key={k} tone={v?'solid':'neutral'}>{k}: {v?'yes':'no'}</Pill>)}</div>
      </Card>
      <Card className="p-5 space-y-2">
        <div className="tracking-lux muted">Search Backends</div>
        {Object.entries(health?.search_backends || {}).map(([k,v]: any) =>
          <div key={k} className="surface rounded-xl px-3 py-2 text-xs flex justify-between"><span>{k}</span><span className="muted">{v.name || v.url || v.type}</span></div>)}
      </Card>
    </div>}

    {tab === 'memory' && <Card className="p-5 space-y-3">
      <div className="tracking-lux muted">Memory & Retention</div>
      <Field label="Retention (days)"><Input type="number" value={settings.memory_retention_days || 365}
        onChange={e => update('memory_retention_days', Number(e.target.value))}/></Field>
      <div className="flex gap-2"><Btn onClick={() => get('/memory/summarize').then(r => toast(`${r.count} memories · top: ${r.top_terms.join(', ')}`,'info'))}>Summarize</Btn></div>
    </Card>}

    {tab === 'system' && <div className="space-y-4">
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
        {Object.entries(health?.resources || {}).slice(0, 8).map(([k,v]) =>
          <Card key={k} className="p-4"><div className="tracking-lux muted">{k}</div>
            <div className="text-lg font-medium mt-1">{typeof v === 'number' ? Math.round(v*100)/100 : String(v).slice(0,20)}</div></Card>)}
      </div>
      <Card className="p-4 flex flex-wrap gap-2">
        <Btn onClick={load}><RefreshCw size={14}/>{tr('refresh')}</Btn>
        <Btn onClick={() => post('/system/maintenance').then(r => toast(`Rotated ${r.logs_rotated}, cleaned ${r.cache_cleaned}`,'ok'))}><Trash2 size={14}/> Maintenance</Btn>
        <Btn onClick={() => post('/system/migrate').then(r => toast(`DB: ${r.tables} tables`,'ok'))}><Database size={14}/> Migrate</Btn>
        <Btn onClick={() => get('/system/backup').then(r => toast(`Backup: ${r.backup}`,'ok')).catch(e=>toast(e.message,'err'))}><Download size={14}/> Backup</Btn>
      </Card>
      {disk && <Card className="p-4 text-xs"><div className="tracking-lux muted mb-2"><HardDrive size={12} className="inline"/> Disk (MB)</div>
        <div className="flex flex-wrap gap-2">{Object.entries(disk.directories_mb || {}).map(([k, v]: [string, any]) => <Pill key={k}>{k}: {String(v)}</Pill>)}</div></Card>}
      <Card className="p-4 border border-rose/30">
        <div className="flex items-center gap-2">
          <Shield size={13} className="text-rose"/>
          <span className="tracking-lux text-rose">{lang === 'fa' ? 'ریست کارخانه' : 'Factory reset'}</span>
          <Pill tone="err">{lang === 'fa' ? 'برگشت‌ناپذیر' : 'irreversible'}</Pill>
        </div>
        <div className="text-xs muted mt-2 leading-relaxed">
          {lang === 'fa'
            ? 'همه چیز را به حالت «اولین اجرا» برمی‌گرداند: گفتگوها، حافظه، تسک‌ها، مدل‌ها و کلیدها، پروژه‌ها و فایل‌های ورک‌اسپیس، مهارت‌های نصب‌شده، لاگ‌ها و کش. سورس کد و تنظیمات پیش‌فرض دست نمی‌خورند.'
            : 'Puts the installation back to a first start: conversations, memory, tasks, providers and keys, projects and workspace files, installed skills, logs and caches. Source code and default config are untouched.'}
        </div>
        {resetInfo && <div className="mt-3 flex flex-wrap gap-1.5">
          <Pill>{lang === 'fa' ? 'گفتگو' : 'chats'}: {resetInfo.counts?.messages ?? '?'}</Pill>
          <Pill>{lang === 'fa' ? 'تسک' : 'tasks'}: {resetInfo.counts?.tasks ?? '?'}</Pill>
          <Pill>{lang === 'fa' ? 'حافظه' : 'memory'}: {resetInfo.counts?.memories ?? '?'}</Pill>
          <Pill>{lang === 'fa' ? 'مدل' : 'models'}: {resetInfo.counts?.providers ?? '?'}</Pill>
          <Pill>{lang === 'fa' ? 'فایل ورک‌اسپیس' : 'workspace files'}: {resetInfo.workspace_files ?? 0}</Pill>
          <Pill>{(Math.round(((resetInfo.workspace_size_bytes || 0) + (resetInfo.data_size_bytes || 0)) / 1024 / 1024 * 10) / 10)} MB</Pill>
        </div>}
        <div className="mt-4 grid sm:grid-cols-[1fr_auto] gap-2 items-end">
          <Field label={lang === 'fa' ? 'برای تأیید بنویسید RESET' : 'Type RESET to confirm'}>
            <Input value={resetWord} onChange={e => setResetWord(e.target.value)} placeholder="RESET"
              disabled={resetting} autoComplete="off"/>
          </Field>
          <Btn variant="danger" disabled={resetting || resetWord.trim().toUpperCase() !== 'RESET'}
            onClick={() => { void runFactoryReset(false) }}>
            <Trash2 size={14}/> {resetting ? (lang === 'fa' ? 'در حال پاک‌سازی…' : 'wiping…')
              : (lang === 'fa' ? 'ریست کامل' : 'Reset everything')}
          </Btn>
        </div>
        {resetResult && <div className="mt-3 text-[11px] muted">
          {lang === 'fa' ? 'پاک شد — ' : 'Wiped — '}
          {Object.entries(resetResult.removed || {}).map(([k, v]) => `${k}: ${v}`).join(' · ')}
          {' · '}{resetResult.ok ? (lang === 'fa' ? 'پایگاه‌داده تازه ساخته شد' : 'database recreated')
            : (lang === 'fa' ? 'ساخت پایگاه‌داده ناموفق' : 'database init failed')}
        </div>}
      </Card>
      <Card className="p-4">
        <div className="tracking-lux muted mb-2 flex items-center gap-1"><Activity size={12}/> {tr('logs')}</div>
        <div className="space-y-1 max-h-72 overflow-auto text-[11px] font-mono">
          {logs.slice().reverse().map(l => <div key={l.id} className="surface rounded-lg px-2.5 py-1.5 flex gap-2">
            <span className="muted shrink-0">{l.created_at?.slice(11,19)}</span>
            <span className="shrink-0 uppercase muted">{l.component}</span>
            <span className="truncate">{l.message}</span></div>)}
        </div>
      </Card>
    </div>}
  </div>
}
