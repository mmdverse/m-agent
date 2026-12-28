import React, { useCallback, useEffect, useState } from 'react'
import { Radio, Square, RefreshCw, Terminal, KeyRound, Server } from 'lucide-react'
import { get, post } from '../services/api'
import { useApp, useLive } from '../stores/AppContext'
import { Btn, Card, Pill, SectionTitle } from '../components/UI'
import { ActivityPanel } from '../components/Timeline'

export const OperationsPage: React.FC = () => {
  const { lang, toast } = useApp()
  const { events } = useLive()
  const [ops, setOps] = useState<any>(null)
  const load = useCallback(async () => {
    try { setOps(await get('/operations')) } catch (e: any) { toast(e.message, 'err') }
  }, [toast])
  useEffect(() => { load(); const id = window.setInterval(load, 4000); return () => clearInterval(id) }, [load, events.length])

  const stop = async (id: string) => {
    try { const r = await post(`/operations/${id}/stop`); toast(r.stopped ? (lang === 'fa' ? 'متوقف شد' : 'Stopped') : (lang === 'fa' ? 'در حال اجرا نیست' : 'Not running'), 'ok'); load() }
    catch (e: any) { toast(e.message, 'err') }
  }

  return <div className="min-h-full w-full min-w-0 overflow-x-clip px-4 md:px-8 py-6">
    <div className="max-w-6xl mx-auto space-y-6 min-w-0">
      <SectionTitle title={lang === 'fa' ? 'پایش یکپارچه عملیات' : 'Unified Operation Monitor'}
        subtitle={lang === 'fa' ? 'اجرای زنده، توقف، نشست‌های SSH، استقرار و اسناد موقت (همه ماسک‌شده)' : 'Live runs, Stop, SSH sessions, deployments and masked ephemeral credentials'}
        action={<Btn variant="subtle" onClick={load}><RefreshCw size={15}/>{lang === 'fa' ? 'به‌روزرسانی' : 'Refresh'}</Btn>}/>

      <div className="grid sm:grid-cols-3 gap-3 min-w-0">
        <Card className="p-4"><div className="text-xs muted flex items-center gap-1.5"><Radio size={13}/>{lang === 'fa' ? 'در حال اجرا' : 'Running'}</div>
          <div className="text-2xl display mt-1">{ops?.running?.length ?? 0}</div></Card>
        <Card className="p-4"><div className="text-xs muted flex items-center gap-1.5"><Server size={13}/>SSH</div>
          <div className="text-2xl display mt-1">{ops?.ssh_sessions?.length ?? 0}</div></Card>
        <Card className="p-4"><div className="text-xs muted flex items-center gap-1.5"><Terminal size={13}/>{lang === 'fa' ? 'استقرارها' : 'Deployments'}</div>
          <div className="text-2xl display mt-1">{ops?.deployments ?? 0}</div></Card>
      </div>

      <Card className="p-5 space-y-3 min-w-0">
        <div className="text-sm font-medium">{lang === 'fa' ? 'وظایف زنده' : 'Active runs'}</div>
        {(ops?.running || []).length === 0 && <div className="text-xs muted">{lang === 'fa' ? 'هیچ اجرای فعالی وجود ندارد' : 'No active runs'}</div>}
        {(ops?.running || []).map((t: any) => <div key={t.id} className="surface rounded-xl p-3 flex flex-wrap items-center gap-3 min-w-0">
          <Pill tone="solid">{t.status}</Pill><span className="text-sm min-w-0 flex-1 break-all">{t.request}</span>
          <Btn variant="danger" size="sm" className="shrink-0" onClick={() => stop(t.id)}><Square size={13}/>{lang === 'fa' ? 'توقف' : 'Stop'}</Btn>
        </div>)}
      </Card>

      <div className="grid lg:grid-cols-2 gap-4 min-w-0">
        <Card className="p-5 space-y-3 min-w-0">
          <div className="text-sm font-medium">{lang === 'fa' ? 'آخرین عملیات‌ها' : 'Recent operations'}</div>
          {(ops?.recent || []).slice(0, 12).map((t: any) => <div key={t.id} className="surface rounded-xl p-3 text-xs space-y-1 min-w-0">
            <div className="flex items-center gap-2 min-w-0"><Pill>{t.status}</Pill><span className="min-w-0 flex-1 break-all">{t.request}</span></div>
            {t.error && <div className="muted break-all">{t.error.slice(0, 220)}</div>}
            <button onClick={() => stop(t.id)} className="muted hover:opacity-80">{lang === 'fa' ? 'توقف / پاک‌سازی اسرید' : 'Stop / purge secrets'}</button>
          </div>)}
        </Card>
        <Card className="p-5 space-y-3 min-w-0">
          <div className="text-sm font-medium flex items-center gap-1.5 min-w-0"><KeyRound size={14}/>{lang === 'fa' ? 'اسناد موقت گفتگو (فقط فراداده)' : 'Ephemeral chat credentials (metadata only)'}</div>
          <pre className="surface rounded-xl p-3 text-[11px] overflow-auto max-w-full break-all">{JSON.stringify(ops?.credentials || {}, null, 2)}</pre>
          {ops?.ssh_sessions?.length > 0 && <div className="space-y-1">
            <div className="text-xs muted">{lang === 'fa' ? 'نشست‌های SSH' : 'SSH sessions'}</div>
            {ops.ssh_sessions.map((s: any) => <div key={s.session_id} className="surface rounded-lg px-3 py-2 text-xs break-all">{s.username}@{s.host}:{s.port} · {s.session_id}</div>)}
          </div>}
        </Card>
      </div>

      <Card className="p-5 space-y-2 min-w-0">
        <div className="text-sm font-medium">{lang === 'fa' ? 'جریان زنده رویدادها' : 'Live Event Stream'}</div>
        <ActivityPanel events={events.slice(-40)}/>
      </Card>
    </div>
  </div>
}
