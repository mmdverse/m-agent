import React, { useCallback, useEffect, useState } from 'react'
import { Copy, Check, RefreshCw, ScrollText, Search, ChevronDown, ChevronUp, Trash2 } from 'lucide-react'
import { del, get } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Modal, Pill, SectionTitle } from '../components/UI'

type LogRow = {
  id: string; ts: string; source: string; level: string;
  component: string; run_id: string; message: string
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return true }
  } catch { /* fall through to legacy copy */ }
  try {
    const el = document.createElement('textarea')
    el.value = text
    el.style.position = 'fixed'; el.style.opacity = '0'
    document.body.appendChild(el)
    el.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(el)
    return ok
  } catch { return false }
}

function stamp(row: LogRow): string {
  if (row.ts) return row.ts.replace('T', ' ').slice(11, 19)
  const m = row.message.match(/^\[?(\d{2}\/\w{3}\/\d{4} \d{2}:\d{2}:\d{2})\]?/)
  if (m) return m[1].slice(11)
  const iso = row.message.match(/^\d{4}-\d{2}-\d{2}[ T](\d{2}:\d{2}:\d{2})/)
  return iso ? iso[1] : ''
}

function formatRow(row: LogRow): string {
  const tag = row.run_id ? `${row.component} · ${row.run_id}` : row.component
  return `[${stamp(row) || '—'}] ${row.level} ${row.source}/${tag}: ${row.message}`
}

export const LogsPage: React.FC = () => {
  const { lang, toast, tr } = useApp()
  const [logs, setLogs] = useState<LogRow[]>([])
  const [counts, setCounts] = useState({ errors: 0, warnings: 0 })
  const [level, setLevel] = useState('ALL')
  const [source, setSource] = useState('all')
  const [search, setSearch] = useState('')
  const [limit, setLimit] = useState(200)
  const [expanded, setExpanded] = useState<string | null>(null)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const [copiedAll, setCopiedAll] = useState(false)
  const [loading, setLoading] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deleteDays, setDeleteDays] = useState(30)
  const [deleteSource, setDeleteSource] = useState('all')
  const [deleting, setDeleting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const q = new URLSearchParams({ limit: String(limit), level, source })
      if (search.trim()) q.set('search', search.trim())
      const r = await get(`/logs?${q.toString()}`)
      setLogs(r.logs || [])
      setCounts({ errors: r.errors || 0, warnings: r.warnings || 0 })
    } catch (e: any) { toast(e.message, 'err') }
    finally { setLoading(false) }
  }, [limit, level, source, search, toast])

  useEffect(() => { const h = setTimeout(load, search ? 250 : 0); return () => clearTimeout(h) }, [load, search])

  const copyOne = async (row: LogRow) => {
    const ok = await copyText(formatRow(row))
    if (ok) {
      setCopiedId(row.id); setTimeout(() => setCopiedId(null), 1400)
      toast(tr('copied'), 'ok')
    } else toast(lang === 'fa' ? 'کپی ناموفق بود' : 'Copy failed', 'err')
  }

  const copyAll = async () => {
    if (!logs.length) return
    const text = logs.map(formatRow).join('\n')
    const ok = await copyText(text)
    if (ok) {
      setCopiedAll(true); setTimeout(() => setCopiedAll(false), 1600)
      toast(lang === 'fa' ? `${logs.length} لاگ کپی شد` : `Copied ${logs.length} logs`, 'ok')
    } else toast(lang === 'fa' ? 'کپی ناموفق بود' : 'Copy failed', 'err')
  }

  const deleteOld = async () => {
    setDeleting(true)
    try {
      const r = await del(`/logs?older_than_days=${deleteDays}&source=${encodeURIComponent(deleteSource)}`)
      toast(lang === 'fa' ? `${r.deleted || 0} لاگ قدیمی حذف شد` : `Deleted ${r.deleted || 0} old logs`, 'ok')
      setDeleteOpen(false)
      await load()
    } catch (e: any) { toast(e.message, 'err') }
    finally { setDeleting(false) }
  }

  const levelColor = (l: string) => l === 'ERROR' ? 'var(--err, #e5484d)'
    : l === 'WARN' ? 'var(--warn, #e5a000)' : 'var(--ok, #3aa76d)'

  return <div className="h-full overflow-y-auto px-3 sm:px-5 py-4">
    <div className="max-w-4xl mx-auto space-y-3">
      <SectionTitle
        title={lang === 'fa' ? 'لاگ‌های بک‌اند' : 'Backend Logs'}
        subtitle={lang === 'fa' ? 'مشاهده، کپی همگانی یا کپی تک‌تک لاگ‌ها برای ارسال هنگام بروز مشکل' : 'Inspect, copy all or copy individual logs to share when reporting an issue'}
        action={<div className="flex flex-wrap items-center gap-1.5">
          <Btn variant="danger" size="sm" onClick={() => setDeleteOpen(true)}><Trash2 size={14}/>{lang === 'fa' ? 'حذف لاگ‌های قدیمی' : 'Delete old logs'}</Btn>
          <Btn variant="subtle" size="sm" onClick={load} title={tr('refresh')}><RefreshCw size={14} className={loading ? 'animate-spin' : ''}/></Btn>
          <Btn variant="primary" size="sm" onClick={copyAll} disabled={!logs.length}>
            {copiedAll ? <Check size={14}/> : <Copy size={14}/>}
            {lang === 'fa' ? 'کپی همگانی' : 'Copy all'}
          </Btn>
        </div>}/>

      <Card className="p-2.5 space-y-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {(['ALL', 'ERROR', 'WARN', 'INFO'] as const).map(l => (
            <button key={l} onClick={() => setLevel(l)}
              className={`px-2.5 py-1 rounded-lg text-[11px] font-medium transition ${
                level === l ? 'bg-ink text-porcelain dark:bg-ivory dark:text-obsidian' : 'surface muted hover:text-ink dark:hover:text-ivory'}`}>
              {l === 'ALL' ? (lang === 'fa' ? 'همه' : 'All')
                : l === 'ERROR' ? (lang === 'fa' ? 'خطا' : 'Error')
                : l === 'WARN' ? (lang === 'fa' ? 'هشدار' : 'Warn') : 'INFO'}
            </button>
          ))}
          <select value={source} onChange={e => setSource(e.target.value)} aria-label="source"
            className="surface rounded-lg text-[11px] px-2 py-1 outline-none">
            <option value="all">{lang === 'fa' ? 'همه منابع' : 'All sources'}</option>
            <option value="events">events</option>
            <option value="files">{lang === 'fa' ? 'همه فایل‌ها' : 'All log files'}</option>
            <option value="server">server.log</option>
            <option value="policy">policy.jsonl</option>
            <option value="searxng">searxng.log</option>
            <option value="app">m-agent.log</option>
          </select>
          <select value={limit} onChange={e => setLimit(Number(e.target.value))} aria-label="limit"
            className="surface rounded-lg text-[11px] px-2 py-1 outline-none">
            {[100, 200, 500, 1000].map(n => <option key={n} value={n}>{n}</option>)}
          </select>
          <div className="relative flex-1 min-w-[130px] ms-auto">
            <Search size={12} className="absolute top-1/2 -translate-y-1/2 start-2 muted"/>
            <input value={search} onChange={e => setSearch(e.target.value)} placeholder={tr('searchPlaceholder')}
              className="w-full surface rounded-lg text-[11px] py-1 ps-6 pe-2 outline-none focus:border-copper"/>
          </div>
        </div>

        <div className="flex items-center gap-2 text-[11px] muted px-1">
          <ScrollText size={12}/><span>{logs.length} {lang === 'fa' ? 'لاگ' : 'logs'}</span>
          {counts.errors > 0 && <Pill tone="err">{counts.errors} {lang === 'fa' ? 'خطا' : 'errors'}</Pill>}
          {counts.warnings > 0 && <Pill tone="outline">{counts.warnings} {lang === 'fa' ? 'هشدار' : 'warnings'}</Pill>}
        </div>

        <div className="space-y-1 max-h-[68dvh] overflow-y-auto no-scrollbar">
          {!logs.length && <div className="text-xs muted text-center py-8">
            {lang === 'fa' ? 'هنوز لاگی ثبت نشده است' : 'No logs recorded yet'}
          </div>}
          {logs.map(row => {
            const isOpen = expanded === row.id
            return <div key={row.id} className="surface rounded-lg px-2 py-1.5 flex items-start gap-2">
              <span className="mt-1.5 w-1.5 h-1.5 rounded-full shrink-0" style={{ background: levelColor(row.level) }}/>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5 text-[10px] muted">
                  <span className="font-mono">{stamp(row) || '—'}</span>
                  <span className="font-semibold" style={{ color: levelColor(row.level) }}>{row.level}</span>
                  <span className="truncate">{row.source}/{row.component}</span>
                  {row.run_id && <span className="font-mono truncate opacity-70">{row.run_id}</span>}
                </div>
                <div onClick={() => setExpanded(isOpen ? null : row.id)}
                  className={`font-mono text-[11px] mt-0.5 cursor-pointer break-all whitespace-pre-wrap ${isOpen ? '' : 'line-clamp-2'}`}>
                  {row.message}
                </div>
              </div>
              <div className="flex items-center gap-0.5 shrink-0">
                <button onClick={() => setExpanded(isOpen ? null : row.id)} title="expand"
                  className="p-1.5 rounded-md muted hover:text-ink dark:hover:text-ivory transition">
                  {isOpen ? <ChevronUp size={13}/> : <ChevronDown size={13}/>}
                </button>
                <button onClick={() => copyOne(row)} title={lang === 'fa' ? 'کپی این لاگ' : 'Copy this log'}
                  aria-label={lang === 'fa' ? 'کپی این لاگ' : 'Copy this log'}
                  className="p-1.5 rounded-md muted hover:text-ink dark:hover:text-ivory transition">
                  {copiedId === row.id ? <Check size={13} style={{ color: 'var(--ok)' }}/> : <Copy size={13}/>}
                </button>
              </div>
            </div>
          })}
        </div>
      </Card>

      <Modal open={deleteOpen} onClose={() => !deleting && setDeleteOpen(false)}
        title={lang === 'fa' ? 'حذف دسته‌ای لاگ‌های قدیمی' : 'Delete old logs'}>
        <div className="space-y-4 text-sm">
          <p className="muted">{lang === 'fa'
            ? 'فقط رکوردهای دارای تاریخ قدیمی‌تر از عدد انتخاب‌شده حذف می‌شوند. خطوط بدون تاریخ حفظ می‌شوند.'
            : 'Only timestamped records older than the selected number of days are deleted. Undated lines are kept.'}</p>
          <label className="block space-y-1.5">
            <span className="text-xs muted">{lang === 'fa' ? 'قدمت (روز)' : 'Older than (days)'}</span>
            <input type="number" min={1} max={3650} value={deleteDays} onChange={e => setDeleteDays(Math.max(1, Number(e.target.value) || 1))}
              className="w-full surface rounded-xl px-3 py-2.5 outline-none focus:border-copper"/>
          </label>
          <label className="block space-y-1.5">
            <span className="text-xs muted">{lang === 'fa' ? 'منبع' : 'Source'}</span>
            <select value={deleteSource} onChange={e => setDeleteSource(e.target.value)}
              className="w-full surface rounded-xl px-3 py-2.5 outline-none focus:border-copper">
              <option value="all">{lang === 'fa' ? 'همه لاگ‌ها' : 'All logs'}</option>
              <option value="events">events</option>
              <option value="files">{lang === 'fa' ? 'همه فایل‌های لاگ' : 'All log files'}</option>
              <option value="server">server.log</option>
              <option value="policy">policy.jsonl</option>
              <option value="searxng">searxng.log</option>
              <option value="app">m-agent.log</option>
            </select>
          </label>
          <div className="flex justify-end gap-2">
            <Btn variant="subtle" onClick={() => setDeleteOpen(false)} disabled={deleting}>{tr('cancel')}</Btn>
            <Btn variant="danger" onClick={deleteOld} disabled={deleting}><Trash2 size={15}/>{deleting ? '…' : (lang === 'fa' ? 'حذف' : 'Delete')}</Btn>
          </div>
        </div>
      </Modal>
    </div>
  </div>
}
