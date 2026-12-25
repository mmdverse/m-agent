import React, { useCallback, useEffect, useState } from 'react'
import { Upload, Eye, ScanText, LayoutTemplate, FileText, Film, RefreshCw } from 'lucide-react'
import { get, post } from '../services/api'
import { useApp } from '../stores/AppContext'
import { Btn, Card, Field, Input, Pill, SectionTitle, Textarea } from '../components/UI'

type Tab = 'vision' | 'ocr' | 'ui' | 'documents' | 'media'
export const StudioPage: React.FC = () => {
  const { lang, toast } = useApp()
  const [tab, setTab] = useState<Tab>('vision')
  const [path, setPath] = useState('')
  const [reference, setReference] = useState('')
  const [prompt, setPrompt] = useState('')
  const [query, setQuery] = useState('')
  const [language, setLanguage] = useState('fas+eng')
  const [out, setOut] = useState<any>(null)
  const [caps, setCaps] = useState<any>(null)
  const [files, setFiles] = useState<string[]>([])
  const load = useCallback(async () => {
    try {
      const [c, m] = await Promise.all([get('/multimodal/capabilities'), get('/multimodal/media')])
      setCaps(c); setFiles((m.media || []).map((x: any) => x.path))
    } catch (e: any) { toast(e.message, 'err') }
  }, [toast])
  useEffect(() => { load() }, [load])
  const run = async (fn: () => Promise<any>) => {
    try { const r = await fn(); setOut(r); toast(lang === 'fa' ? 'اجرا شد' : 'Executed', 'ok'); load() }
    catch (e: any) { setOut({ error: e.message }); toast(e.message, 'err') }
  }
  const upload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]; if (!f) return
    const fd = new FormData(); fd.append('file', f)
    try {
      const r = await fetch('/api/files/upload', { method: 'POST', body: fd }).then(r => r.json())
      if (r.path) { setPath(r.path); setReference(r.path); toast(`${f.name} ✓`, 'ok'); load() }
      else toast(r.detail || 'Upload failed', 'err')
    } catch (err: any) { toast(err.message, 'err') }
    e.target.value = ''
  }
  const tabs: {k: Tab, icon: React.ReactNode, label: string}[] = [
    {k:'vision', icon:<Eye size={15}/>, label:'Vision'},
    {k:'ocr', icon:<ScanText size={15}/>, label:'OCR'},
    {k:'ui', icon:<LayoutTemplate size={15}/>, label:lang === 'fa' ? 'تصویر به کد' : 'Screenshot → Code'},
    {k:'documents', icon:<FileText size={15}/>, label:lang === 'fa' ? 'اسناد' : 'Documents'},
    {k:'media', icon:<Film size={15}/>, label:lang === 'fa' ? 'صوت و ویدیو' : 'Audio / Video'},
  ]
  return <div className="h-full overflow-y-auto px-4 md:px-8 py-6">
    <div className="max-w-6xl mx-auto space-y-5">
      <SectionTitle title={lang === 'fa' ? 'استودیو چندرسانه‌ای' : 'Multimodal Studio'}
        subtitle={lang === 'fa' ? 'تحلیل واقعی تصویر با مدل Vision، OCR، بازسازی رابط، اسناد و رسانه — بدون نتیجه ساختگی.' : 'Real Vision, OCR, UI reconstruction, documents and media — never fabricated.'}
        action={<label className="inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm surface-2 cursor-pointer"><Upload size={15}/>{lang === 'fa' ? 'بارگذاری' : 'Upload'}<input type="file" className="hidden" onChange={upload}/></label>}/>
      <div className="flex flex-wrap gap-2">{tabs.map(t => <Btn key={t.k} variant={tab === t.k ? 'primary' : 'subtle'} size="sm" onClick={() => setTab(t.k)}>{t.icon}{t.label}</Btn>)}</div>

      <Card className="p-4 flex flex-wrap items-center gap-2 text-xs">
        <Pill>Tesseract: {caps?.tesseract ? 'OK' : 'unavailable'}</Pill>
        <Pill>Pillow: OK</Pill>
        <Pill>ffmpeg: {caps?.audio_video?.ffmpeg ? 'OK' : 'unavailable'}</Pill>
        <Pill>ffprobe: {caps?.audio_video?.ffprobe ? 'OK' : 'unavailable'}</Pill>
        <Pill>TTS: {caps?.audio_video?.local_tts ? 'local espeak' : 'provider only'}</Pill>
        {files.length > 0 && <select onChange={e => { setPath(e.target.value); setReference(e.target.value) }} value={path}
          className="surface rounded-lg px-2 py-1 text-xs outline-none"><option value="">{lang === 'fa' ? 'فایل‌های بارگذاری‌شده' : 'Uploaded media'}</option>
          {files.map(f => <option key={f} value={f}>{f}</option>)}</select>}
      </Card>

      {tab === 'vision' && <Card className="p-5 space-y-3">
        <Field label="path"><Input value={path} onChange={e => setPath(e.target.value)} placeholder="uploads/image.png"/></Field>
        <Field label="prompt"><Textarea rows={2} value={prompt} onChange={e => setPrompt(e.target.value)} placeholder="Describe layout, visible text, typography, colors…"/></Field>
        <Btn variant="primary" onClick={() => run(() => post('/multimodal/vision', { path, prompt }))}>{lang === 'fa' ? 'تحلیل Vision' : 'Analyze Vision'}</Btn>
      </Card>}

      {tab === 'ocr' && <Card className="p-5 space-y-3">
        <Field label="path"><Input value={path} onChange={e => setPath(e.target.value)}/></Field>
        <Field label="language"><Input value={language} onChange={e => setLanguage(e.target.value)} placeholder="fas+eng"/></Field>
        <Btn variant="primary" onClick={() => run(() => post('/multimodal/ocr', { path, language }))}>{lang === 'fa' ? 'استخراج متن (OCR)' : 'Extract Text (OCR)'}</Btn>
      </Card>}

      {tab === 'ui' && <Card className="p-5 space-y-3">
        <Field label={lang === 'fa' ? 'تصویر مرجع' : 'Reference screenshot'}><Input value={reference || path} onChange={e => { setReference(e.target.value); setPath(e.target.value) }}/></Field>
        <p className="text-xs muted">{lang === 'fa' ? 'استخراج مشخصات UI با مدل Vision، ساخت HTML/CSS واقعی و مقایسه پیکسلی در صورت availability کرومیوم.' : 'Extract structured UI spec with Vision, generate real HTML/CSS, run visual comparison when Chromium is available.'}</p>
        <Btn variant="primary" onClick={() => run(() => post('/multimodal/ui-reconstruct', { reference: reference || path }))}>{lang === 'fa' ? 'بازسازی رابط' : 'Reconstruct UI'}</Btn>
      </Card>}

      {tab === 'documents' && <Card className="p-5 space-y-3">
        <Field label="path"><Input value={path} onChange={e => setPath(e.target.value)} placeholder="uploads/report.pdf"/></Field>
        <Field label={lang === 'fa' ? 'جستجو در اسناد (مسیرها با کاما)' : 'Search documents (comma-separated paths)'}><Input value={query} onChange={e => setQuery(e.target.value)}/></Field>
        <div className="flex flex-wrap gap-2">
          <Btn variant="primary" onClick={() => run(() => get(`/documents/read?path=${encodeURIComponent(path)}`))}>{lang === 'fa' ? 'خواندن' : 'Read'}</Btn>
          <Btn onClick={() => run(() => get(`/documents/tables?path=${encodeURIComponent(path)}`))}>{lang === 'fa' ? 'جداول' : 'Tables'}</Btn>
          <Btn onClick={() => run(() => post('/documents/search', { paths: query.split(',').map(s => s.trim()).filter(Boolean), query: path }))}>{lang === 'fa' ? 'جستجو' : 'Search'}</Btn>
        </div>
      </Card>}

      {tab === 'media' && <Card className="p-5 space-y-3">
        <Field label="path"><Input value={path} onChange={e => setPath(e.target.value)} placeholder="uploads/audio.mp3"/></Field>
        <div className="flex flex-wrap gap-2">
          <Btn onClick={() => run(() => get(`/media/probe?path=${encodeURIComponent(path)}`))}>{lang === 'fa' ? 'فراداده' : 'Metadata'}</Btn>
          <Btn onClick={() => run(() => post('/media/frames', { path }))}>{lang === 'fa' ? 'فریم‌های ویدیو' : 'Video Frames'}</Btn>
          <Btn onClick={() => run(() => post('/media/transcribe', { path }))}>{lang === 'fa' ? 'رونویسی صوت' : 'Transcribe'}</Btn>
          <Btn onClick={() => run(() => post('/media/tts', { text: prompt || 'Hello from m-agent' }))}>TTS</Btn>
        </div>
      </Card>}

      <Card className="p-5"><div className="text-sm font-medium mb-2 flex items-center gap-2"><RefreshCw size={14}/>{lang === 'fa' ? 'نتیجه واقعی' : 'Real Execution Result'}</div>
        <pre className="surface rounded-xl p-3 text-[11px] overflow-auto max-h-[60vh] whitespace-pre-wrap">{JSON.stringify(out || {}, null, 2)}</pre></Card>
    </div>
  </div>
}
