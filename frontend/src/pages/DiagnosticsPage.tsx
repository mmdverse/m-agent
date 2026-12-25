import React, { useCallback, useEffect, useState } from 'react'
import { Stethoscope, Cpu, RefreshCw, Play } from 'lucide-react'
import { get, post } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Pill, SectionTitle } from '../components/UI'

export const DiagnosticsPage: React.FC = () => {
  const { lang, toast } = useApp()
  const [report, setReport] = useState<any>(null)
  const [recovery, setRecovery] = useState<any>(null)
  const [caps, setCaps] = useState<any>(null)
  const load = useCallback(async () => {
    try {
      const [d, c] = await Promise.all([get('/diagnostics'), get('/capabilities')])
      setReport(d); setCaps(c)
    } catch (e: any) { toast(e.message, 'err') }
  }, [toast])
  useEffect(() => { load() }, [load])
  const recover = async () => {
    try { setRecovery(await post('/diagnostics/recover', { allowed: true })); toast(lang === 'fa' ? 'بازیابی اجرا شد' : 'Recovery executed', 'ok'); load() }
    catch (e: any) { toast(e.message, 'err') }
  }
  return <div className="h-full overflow-y-auto px-4 md:px-8 py-6">
    <div className="max-w-6xl mx-auto space-y-5">
      <SectionTitle title={lang === 'fa' ? 'خودآزمایی و فهرست قابلیت مدل‌ها' : 'Self-Diagnostics & Model Capability Registry'}
        subtitle={lang === 'fa' ? 'بررسی واقعی تمام زیرساخت‌ها، بازیابی مجاز و ثبت قابلیت تأییدشده مدل‌ها' : 'Real subsystem checks, permitted recovery and verified model capability flags'}
        action={<div className="flex gap-2"><Btn variant="subtle" onClick={load}><RefreshCw size={15}/></Btn><Btn variant="primary" onClick={recover}><Play size={14}/>{lang === 'fa' ? 'تشخیص و بازیابی' : 'Diagnose & Recover'}</Btn></div>}/>

      <div className="grid sm:grid-cols-3 gap-3">
        <Card className="p-4"><div className="text-xs muted flex items-center gap-1.5"><Stethoscope size={13}/>{lang === 'fa' ? 'وضعیت' : 'Status'}</div><div className="text-2xl display mt-1">{report?.status || '…'}</div></Card>
        <Card className="p-4"><div className="text-xs muted flex items-center gap-1.5"><Cpu size={13}/>{lang === 'fa' ? 'بررسی‌های موفق' : 'Checks passed'}</div><div className="text-2xl display mt-1">{report?.ok ?? 0}/{report?.total ?? 0}</div></Card>
        <Card className="p-4"><div className="text-xs muted">{lang === 'fa' ? 'مدل‌های پیکربندی‌شده' : 'Configured models'}</div><div className="text-2xl display mt-1">{caps?.models?.length ?? 0}</div></Card>
      </div>

      <Card className="p-5 space-y-2">
        <div className="text-sm font-medium">{lang === 'fa' ? 'نتایج بررسی subsystem' : 'Subsystem Checks'}</div>
        {(report?.checks || []).map((c: any) => <div key={c.name} className="surface rounded-xl px-3 py-2 text-xs flex items-center gap-2">
          <Pill tone={c.status === 'ok' ? 'solid' : 'outline'}>{c.status}</Pill>
          <span className="font-medium w-24 sm:w-32 truncate shrink-0">{c.name}</span>
          <span className="muted flex-1 truncate">{String(c.detail || '')}</span>
          <span className="muted">{c.duration_ms}ms</span>
        </div>)}
      </Card>

      {recovery && <Card className="p-5 space-y-2"><div className="text-sm font-medium">{lang === 'fa' ? 'اقدامات بازیابی' : 'Recovery Actions'}</div>
        <pre className="surface rounded-xl p-3 text-[11px] overflow-auto">{JSON.stringify(recovery.actions || [], null, 2)}</pre></Card>}

      <Card className="p-5 space-y-2">
        <div className="text-sm font-medium">{lang === 'fa' ? 'قابلیت‌های مدل‌ها' : 'Model Capabilities'}</div>
        {(caps?.models || []).length === 0 && <div className="text-xs muted">{lang === 'fa' ? 'هنوز مدلی اضافه نشده است' : 'No models configured yet'}</div>}
        {(caps?.models || []).map((m: any) => <div key={m.id} className="surface rounded-xl p-3 text-xs space-y-1">
          <div className="flex items-center gap-2"><span className="font-medium">{m.display_name}</span><Pill>{m.status}</Pill>
            {m.capabilities?.verified && <Pill tone="solid">verified</Pill>}</div>
          <div className="muted break-all">{JSON.stringify(m.capabilities || {})}</div>
          <Btn size="sm" onClick={async () => { await post(`/capabilities/probe/${m.id}`); load(); toast('Probed', 'ok') }}>Probe</Btn>
        </div>)}
      </Card>
    </div>
  </div>
}
