import React, { useEffect, useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import type { LucideIcon } from 'lucide-react'
import { MessageSquare, FolderKanban, Bot, PlugZap, Globe, Network, Sparkles, Files,
  Brain, Settings, Menu, X, Sun, Moon, Monitor, Languages, Radio, Server,
  Layers, Stethoscope, MoreHorizontal, ShieldCheck } from 'lucide-react'
import type { NavKey } from '../types'
import { navKeys, t } from '../services/i18n'
import { useApp } from '../stores/AppContext'
import { get } from '../services/api'

const icons: Record<NavKey, LucideIcon> = {
  chat: MessageSquare, projects: FolderKanban, agents: Bot, providers: PlugZap,
  browser: Globe, mcp: Network, skills: Sparkles, files: Files, memory: Brain, settings: Settings,
  operations: Radio, infrastructure: Server, studio: Layers, diagnostics: Stethoscope,
}

const groups: { label: string; keys: NavKey[] }[] = [
  { label: 'core', keys: ['chat', 'operations', 'providers'] },
  { label: 'workspace', keys: ['projects', 'agents', 'browser', 'mcp', 'skills', 'files', 'memory', 'studio'] },
  { label: 'system', keys: ['infrastructure', 'diagnostics', 'settings'] },
]
const mobilePrimary: NavKey[] = ['chat', 'operations', 'providers', 'files']

export const Sidebar: React.FC<{ active: NavKey; onSelect: (k: NavKey) => void }> = ({ active, onSelect }) => {
  const { lang, setLang, theme, setTheme, tr } = useApp()
  const [open, setOpen] = useState(false)
  const [health, setHealth] = useState<any>(null)
  useEffect(() => { get('/system/health').then(setHealth).catch(() => {}) }, [active])
  useEffect(() => { setOpen(false) }, [active])

  const choose = (k: NavKey) => { onSelect(k); setOpen(false) }

  const brand = (
    <div className="px-4 py-5 flex items-center gap-3">
      <div className="relative w-10 h-10 rounded-full flex items-center justify-center shrink-0"
        style={{ background: 'linear-gradient(145deg, #F0FAFF 0%, #9BD8FF 40%, #38A1E8 78%, #1873B5 100%)',
                 boxShadow: '0 6px 20px -8px rgba(201,123,75,.65), inset 0 1px 2px rgba(255,255,255,.6)' }}>
        <div className="w-3 h-3 rounded-full bg-white/80 blur-[.5px]" />
      </div>
      <div className="min-w-0">
        <div className="font-semibold tracking-tight text-base leading-tight">m-agent</div>
        <div className="tracking-lux muted mt-0.5">{lang === 'fa' ? 'فضای کاری مستقل' : 'autonomous workspace'}</div>
      </div>
    </div>
  )

  const nav = (
    <nav className="flex-1 px-3 space-y-4 overflow-y-auto no-scrollbar">
      {groups.map(g => <div key={g.label} className="space-y-1">
        <div className="px-3 pb-1 tracking-lux muted">{g.label === 'core' ? (lang === 'fa' ? 'اصلی' : 'Core')
          : g.label === 'workspace' ? (lang === 'fa' ? 'فضای کار' : 'Workspace')
          : (lang === 'fa' ? 'سامانه' : 'System')}</div>
        {g.keys.map(k => {
          const Icon = icons[k]
          const isAct = active === k
          return <button key={k} onClick={() => choose(k)}
            className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm transition-all relative ${
              isAct ? 'text-white dark:text-[#221A14] font-medium shadow-warm'
                    : 'hover:bg-copper-soft/60 dark:hover:bg-copper/15 muted hover:text-ink dark:hover:text-ivory'}`}>
            {isAct && <motion.span layoutId="nav-active" transition={{ type: 'spring', stiffness: 380, damping: 32 }}
              className="absolute inset-0 rounded-xl bg-gradient-to-br from-[#38A1E8] to-[#1B7FC4] dark:from-[#6CCBFF] dark:to-[#2E96DC]" />}
            <Icon size={17} className="relative z-10 shrink-0"/>
            <span className="relative z-10 truncate">{t(lang, k)}</span>
            {k === 'providers' && (health?.providers ?? 0) > 0 &&
              <span className="relative z-10 ms-auto text-[10px] px-1.5 py-0.5 rounded-full bg-black/15 dark:bg-black/15">{health.providers}</span>}
          </button>
        })}
      </div>)}
    </nav>
  )

  const footer = (
    <div className="p-3 space-y-2.5 border-t hairline">
      <div className="flex items-center gap-1 rounded-xl surface p-1">
        {(['light','dark','system'] as const).map(m => {
          const Icon = m === 'dark' ? Moon : m === 'light' ? Sun : Monitor
          return <button key={m} onClick={() => setTheme(m)} title={tr(m)} aria-label={tr(m)}
            className={`flex-1 flex items-center justify-center py-2 rounded-lg transition ${
              theme === m ? 'bg-ink text-porcelain dark:bg-ivory dark:text-obsidian shadow-sm' : 'muted hover:text-ink dark:hover:text-ivory'}`}>
            <Icon size={15}/>
          </button>
        })}
      </div>
      <button onClick={() => setLang(lang === 'fa' ? 'en' : 'fa')}
        className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl text-xs surface muted hover:border-copper/40 transition">
        <Languages size={14}/>{lang === 'fa' ? 'English' : 'فارسی'}
      </button>
      <div className="flex items-center justify-between px-2 pt-1 text-[11px] muted">
        <span className="flex items-center gap-1.5">
          <span className="w-2 h-2 rounded-full" style={{ background: health?.status === 'ok' ? 'var(--ok)' : 'var(--warn)' }} />
          {health?.status === 'ok' ? 'Local OK' : 'Starting'}
        </span>
        <span>127.0.0.1</span>
      </div>
    </div>
  )

  const content = <div className="flex flex-col h-full">{brand}{nav}{footer}</div>

  return <>
    {/* Desktop sidebar */}
    <aside className="hidden md:flex md:w-60 lg:w-64 shrink-0 border-e hairline h-full">{content}</aside>

    {/* Mobile top bar */}
    <div className="md:hidden flex items-center justify-between px-3 safe-top min-h-14 shrink-0 border-b hairline glass z-30">
      <button onClick={() => setOpen(true)} className="p-2.5 rounded-xl surface active:scale-95 transition" aria-label="Menu"><Menu size={19}/></button>
      <button onClick={() => choose('chat')} className="flex items-center gap-2">
        <span className="w-6 h-6 rounded-full" style={{ background: 'linear-gradient(145deg, #F0FAFF 0%, #9BD8FF 40%, #38A1E8 78%, #1873B5 100%)' }}/>
        <span className="font-semibold tracking-tight">m-agent</span>
        {health?.status === 'ok' && <ShieldCheck size={13} style={{ color: 'var(--ok)' }}/>}
      </button>
      <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
        className="p-2.5 rounded-xl surface active:scale-95 transition" aria-label="Toggle theme">
        {theme === 'dark' ? <Sun size={18}/> : <Moon size={18}/>}
      </button>
    </div>

    {/* Mobile bottom navigation */}
    <nav className="md:hidden fixed bottom-0 inset-x-0 z-30 glass border-t hairline pb-safe-nav"
      style={{ height: 'calc(var(--mobile-nav-h) + env(safe-area-inset-bottom, 0px))' }}>
      <div className="flex items-stretch h-[66px]">
        {mobilePrimary.map(k => {
          const Icon = icons[k]; const isAct = active === k
          return <button key={k} onClick={() => choose(k)}
            className="flex-1 flex flex-col items-center justify-center gap-1 relative min-w-0">
            {isAct && <motion.span layoutId="mobile-nav-active" transition={{ type: 'spring', stiffness: 400, damping: 30 }}
              className="absolute top-1.5 w-10 h-1 rounded-full" style={{ background: 'var(--accent)' }}/>}
            <Icon size={19} style={{ color: isAct ? 'var(--accent)' : undefined }}
              className={isAct ? '' : 'muted'}/>
            <span className={`text-[10px] truncate ${isAct ? 'font-medium accent-text' : 'muted'}`}>{t(lang, k)}</span>
          </button>
        })}
        <button onClick={() => setOpen(true)}
          className="flex-1 flex flex-col items-center justify-center gap-1 min-w-0">
          <MoreHorizontal size={19} className="muted"/>
          <span className="text-[10px] muted truncate">{tr('more')}</span>
        </button>
      </div>
    </nav>

    {/* Mobile drawer */}
    <AnimatePresence>{open && <>
      <motion.div className="fixed inset-0 bg-black/45 backdrop-blur-[2px] z-40 md:hidden"
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setOpen(false)}/>
      <motion.aside initial={{ x: lang === 'fa' ? '-100%' : '100%' }} animate={{ x: 0 }}
        exit={{ x: lang === 'fa' ? '-100%' : '100%' }}
        transition={{ type: 'spring', damping: 28, stiffness: 280 }}
        className="fixed top-0 bottom-0 w-[78vw] max-w-[320px] surface-2 z-50 md:hidden shadow-luxury safe-top">
        <button onClick={() => setOpen(false)} className="absolute top-4 end-4 p-2 rounded-xl surface z-10" aria-label={tr('close')}><X size={17}/></button>
        {content}
      </motion.aside>
    </>}</AnimatePresence>
  </>
}
