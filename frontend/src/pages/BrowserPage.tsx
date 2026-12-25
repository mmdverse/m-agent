import React, { useEffect, useState } from 'react'
import { Globe, ArrowLeft, ArrowRight, RotateCw, Plus, X, Search, Download, AlertCircle } from 'lucide-react'
import { get, post } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Pill, SectionTitle } from '../components/UI'

export const BrowserPage: React.FC = () => {
  const { tr, lang, toast } = useApp()
  const [caps, setCaps] = useState<any>(null)
  const [tabs, setTabs] = useState<any[]>([])
  const [active, setActive] = useState<string | null>(null)
  const [url, setUrl] = useState('')
  const [q, setQ] = useState('')
  const [results, setResults] = useState<any[]>([])
  const loadTabs = () => get('/browser/tabs').then(r => { setTabs(r.tabs||[]); setActive(a => a || r.tabs?.[0]?.id || null) }).catch(() => {})
  useEffect(() => { get('/browser/capabilities').then(setCaps).catch(()=>{}); loadTabs() }, [])
  const tab = tabs.find(t => t.id === active)
  const nav = async (u: string) => {
    if (!u) return
    try { const r = await post('/browser/navigate', { url: u, tab_id: active }); setUrl(r.url); loadTabs() }
    catch (e:any) { toast(e.message,'err') }
  }
  const action = async (body: any) => {
    try { const r = await post('/browser/action', { tab_id: active, ...body }); if (r?.url) setUrl(r.url); loadTabs(); return r }
    catch (e:any) { toast(e.message,'err') }
  }

  return <div className="p-4 md:p-8 max-w-6xl mx-auto space-y-5">
    <SectionTitle title={tr('browser')} subtitle={lang==='fa'?'مرورگر قابل جایگزینی · وضعیت واقعی Backend':'Replaceable browser adapter · honest backend capability reporting'}
      action={<Pill>{caps?.mode || '…'}</Pill>}/>

    {caps && !caps.playwright_available && <Card className="p-3 flex items-start gap-2 text-xs muted">
      <AlertCircle size={15} className="shrink-0 mt-0.5"/>
      <span>{caps.playwright_reason}. {lang==='fa'
        ? 'ناوبری، استخراج متن، لینک‌ها، تاریخچه و بارگذاری واقعی کار می‌کند؛ خودکارسازی تعاملی (کلیک فرم/عکس) در دسترس نیست.'
        : 'Navigation, text/link extraction, history and downloads work for real; interactive automation is unavailable.'}</span>
    </Card>}

    {/* Search bar */}
    <div className="flex gap-2">
      <Input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key==='Enter' &&
        post('/search', { query: q }).then(r => setResults(r.results||[])).catch(e => toast(e.message,'err'))}
        placeholder={lang==='fa'?'جستجو در وب (DDGS / SearXNG / HTML)…':'Search the web (DDGS / SearXNG / HTML)…'}/>
      <Btn variant="primary" onClick={() => post('/search', { query: q }).then(r => setResults(r.results||[])).catch(e => toast(e.message,'err'))}><Search size={16}/></Btn>
    </div>
    {results.length > 0 && <Card className="divide-y hairline">
      {results.map((r,i) => <div key={i} className="p-3 text-xs space-y-1">
        <button onClick={() => { setUrl(r.url); nav(r.url); setResults([]) }} className="font-medium hover:underline text-start">{r.title}</button>
        <div className="muted line-clamp-2">{r.snippet}</div>
        <div className="muted" dir="ltr">{r.url} · {r.source}</div>
      </div>)}
    </Card>}

    {/* Tabs */}
    <div className="flex items-center gap-1 overflow-x-auto no-scrollbar pb-1">
      {tabs.map(t => <button key={t.id} onClick={() => setActive(t.id)}
        className={`px-3 py-1.5 rounded-t-xl text-xs shrink-0 flex items-center gap-2 ${t.id===active ? 'bg-ink text-porcelain dark:bg-ivory dark:text-obsidian' : 'surface'}`}>
        <span className="max-w-[140px] truncate">{t.title || 'New tab'}</span>
        <span onClick={async e => { e.stopPropagation(); await fetch(`/api/browser/tabs/${t.id}`, {method:'DELETE'}); loadTabs() }}><X size={11}/></span>
      </button>)}
      <Btn size="sm" variant="ghost" onClick={() => post('/browser/tabs').then(loadTabs)}><Plus size={14}/></Btn>
    </div>

    <Card className="p-3 space-y-3">
      <div className="flex gap-2 items-center">
        <Btn size="sm" variant="ghost" onClick={() => post('/browser/back', { tab_id: active }).then(r => setUrl(r.url)).catch(e=>toast(e.message,'err'))}><ArrowLeft size={15}/></Btn>
        <Btn size="sm" variant="ghost" onClick={() => post('/browser/forward', { tab_id: active }).then(r => setUrl(r.url)).catch(e=>toast(e.message,'err'))}><ArrowRight size={15}/></Btn>
        <Input dir="ltr" value={url} onChange={e => setUrl(e.target.value)} onKeyDown={e => e.key==='Enter' && nav(url)} placeholder="https://example.com"/>
        <Btn size="sm" variant="primary" onClick={() => nav(url)}><RotateCw size={14}/></Btn>
      </div>
      {tab && <div className="space-y-2 text-xs">
        <div className="flex justify-between gap-2"><span className="font-medium truncate">{tab.title}</span>
          <span className="muted">{tab.status_code}</span></div>
        <pre className="surface rounded-xl p-4 whitespace-pre-wrap max-h-[50vh] overflow-auto leading-relaxed">{tab.text || (lang==='fa'?'صفحه‌ای باز نشده است':'No page loaded')}</pre>
        <div className="flex flex-wrap gap-2">
          <Btn size="sm" onClick={() => action({ action:'inspect' })}>Inspect</Btn>
          <Btn size="sm" onClick={() => action({ action:'click', selector: prompt('Link text or href:') || '' })}>Click link</Btn>
          {caps?.playwright_available && <Btn size="sm" onClick={() => action({ action:'screenshot', path: 'outputs/screenshot.png' })}><Download size={13}/> Screenshot</Btn>}
        </div>
        {tab.links?.length > 0 && <div><div className="tracking-lux muted mb-1">Links ({tab.links.length})</div>
          <div className="flex flex-wrap gap-1.5 max-h-32 overflow-auto">
            {tab.links.slice(0,25).map((l:any,i:number) => <button key={i} onClick={() => nav(l.url)}
              className="surface rounded-lg px-2 py-1 max-w-[200px] truncate">{l.text || l.url}</button>)}
          </div></div>}
      </div>}
    </Card>
  </div>
}
