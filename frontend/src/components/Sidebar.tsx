import React, { useEffect, useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import type { LucideIcon } from 'lucide-react'
import { MessageSquare, FolderKanban, Bot, PlugZap, Globe, Network, Sparkles, Files,
  Brain, Settings, Menu, X, Sun, Moon, Monitor, Languages, Radio, Server,
  Layers, Stethoscope, MoreHorizontal, Plus, Trash2, Activity, Cpu, ScrollText } from 'lucide-react'
import type { NavKey } from '../types'
import { t } from '../services/i18n'
import { useApp } from '../stores/AppContext'
import { get } from '../services/api'
import BranchedMenu, { type BranchedMenuItem } from '../reactbits/BranchedMenu'

const icons: Record<NavKey, LucideIcon> = {
  chat: MessageSquare, projects: FolderKanban, agents: Bot, providers: PlugZap,
  browser: Globe, mcp: Network, skills: Sparkles, files: Files, memory: Brain, settings: Settings,
  operations: Radio, infrastructure: Server, studio: Layers, diagnostics: Stethoscope, logs: ScrollText,
}

const groups: { label: string; keys: NavKey[] }[] = [
  { label: 'core', keys: ['chat', 'operations', 'providers'] },
  { label: 'workspace', keys: ['projects', 'agents', 'browser', 'mcp', 'skills', 'files', 'memory', 'studio'] },
  { label: 'system', keys: ['infrastructure', 'diagnostics', 'settings', 'logs'] },
]
const mobilePrimary: NavKey[] = ['chat', 'operations', 'providers', 'files']

export const Sidebar: React.FC<{ active: NavKey; onSelect: (k: NavKey) => void }> = ({ active, onSelect }) => {
  const { lang, setLang, theme, setTheme, tr,
    conversations, activeConvId, openConversation, deleteConversation, newConversation,
    providers, model, setModel, setShowActivity } = useApp()
  const [open, setOpen] = useState(false)
  const [health, setHealth] = useState<any>(null)
  useEffect(() => { get('/system/health').then(setHealth).catch(() => {}) }, [active])
  useEffect(() => { setOpen(false) }, [active])

  const choose = (k: NavKey) => { onSelect(k); setOpen(false) }

  const models = providers.flatMap(p => (p.models || []).filter((m: any) => m.enabled).map((m: any) => ({
    id: m.id, label: `${p.name} · ${m.display_name}`,
  })))

  const brand = (
    <div className="px-4 py-5 flex items-center gap-3 min-w-0">
      <div className="min-w-0">
        <div className="font-semibold tracking-tight text-base leading-tight">m-agent</div>
        <div className="tracking-lux muted mt-0.5">{lang === 'fa' ? 'فضای کاری مستقل' : 'autonomous workspace'}</div>
      </div>
    </div>
  )

  // Chat manager lives here (desktop sidebar + hamburger drawer), replacing the extra header panel.
  const chatManager = (
    <div className="px-3 pb-3 space-y-2 border-b hairline min-w-0">
      <div className="flex gap-1.5">
        <button onClick={() => { newConversation(); choose('chat') }}
          className="flex-1 flex items-center justify-center gap-1.5 py-2.5 px-3 rounded-xl text-xs font-medium text-white bg-gradient-to-br from-[#3B424F] to-[#252A33] shadow-warm active:scale-[.98] transition">
          <Plus size={15}/>{tr('newChat')}
        </button>
        <button onClick={() => { setShowActivity(true); choose('chat') }} title={tr('activity')} aria-label={tr('activity')}
          className="p-2.5 rounded-xl surface muted hover:text-ink dark:hover:text-ivory transition">
          <Activity size={15}/>
        </button>
      </div>
      <div className="relative">
        <Cpu size={13} className="pointer-events-none absolute top-1/2 -translate-y-1/2 start-2.5 muted"/>
        <select value={model} onChange={e => setModel(e.target.value)} aria-label={tr('autoModel')}
          className="w-full surface rounded-xl text-xs py-2 ps-7 pe-2 outline-none focus:border-copper transition">
          <option value="auto">{lang === 'fa' ? 'خودکار' : 'Auto'}</option>
          {models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
        </select>
      </div>
      <div className="max-h-48 overflow-y-auto no-scrollbar space-y-0.5">
        {conversations.map(c => <div key={c.id}
          className={`flex items-center gap-1 rounded-xl text-xs transition ${
            activeConvId === c.id ? 'surface-2 font-medium' : 'hover:bg-copper-soft/40 dark:hover:bg-copper/10'}`}
          style={activeConvId === c.id ? { boxShadow: 'inset 3px 0 0 var(--accent)' } : undefined}>
          <button onClick={async () => { await openConversation(c.id); choose('chat') }}
            className="flex-1 min-w-0 text-start px-3 py-2 truncate muted hover:text-ink dark:hover:text-ivory">
            {c.title}
          </button>
          <button onClick={() => deleteConversation(c.id)} title={lang === 'fa' ? 'حذف گفتگو' : 'Delete conversation'}
            aria-label={`delete ${c.title}`}
            className="muted hover:text-rose p-2 shrink-0 transition"><Trash2 size={13}/></button>
        </div>)}
        {!conversations.length && <div className="text-[11px] muted px-3 py-2 text-center">
          {lang === 'fa' ? 'تاریخچه‌ای نیست' : 'No conversations yet'}
        </div>}
      </div>
    </div>
  )

  const nav = (
    <nav className="flex-1 min-w-0 px-3 pt-3 space-y-4 overflow-y-auto no-scrollbar">
      {groups.map(g => <div key={g.label} className="space-y-1">
        <div className="px-3 pb-1 tracking-lux muted">{g.label === 'core' ? (lang === 'fa' ? 'اصلی' : 'Core')
          : g.label === 'workspace' ? (lang === 'fa' ? 'فضای کار' : 'Workspace')
          : (lang === 'fa' ? 'سامانه' : 'System')}</div>
        {g.keys.map(k => {
          const Icon = icons[k]
          const isAct = active === k
          return <button key={k} onClick={() => choose(k)}
            className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm transition-all relative ${
              isAct ? 'text-white font-medium shadow-warm'
                    : 'hover:bg-copper-soft/60 dark:hover:bg-copper/15 muted hover:text-ink dark:hover:text-ivory'}`}>
            {isAct && <motion.span layoutId="nav-active" transition={{ type: 'spring', stiffness: 380, damping: 32 }}
              className="absolute inset-0 rounded-xl bg-gradient-to-br from-[#3B424F] to-[#252A33]" />}
            <Icon size={17} className="relative z-10 shrink-0"/>
            <span className="relative z-10 truncate">{k === 'logs' ? t(lang, 'backendLogs') : t(lang, k)}</span>
            {k === 'providers' && (health?.providers ?? 0) > 0 &&
              <span className="relative z-10 ms-auto text-[10px] px-1.5 py-0.5 rounded-full bg-black/15 dark:bg-black/15">{health.providers}</span>}
          </button>
        })}
      </div>)}
    </nav>
  )

  const footer = (
    <div className="p-3 space-y-2.5 border-t hairline min-w-0">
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

  const content = <div className="flex flex-col h-full min-w-0">{brand}{chatManager}{nav}{footer}</div>

  return <>
    {/* Desktop sidebar */}
    <aside className="hidden md:flex md:w-60 lg:w-64 min-w-0 shrink-0 border-e hairline h-full">{content}</aside>

    {/* Mobile top bar */}
    <div className="md:hidden flex items-center justify-between px-3 safe-top min-h-14 shrink-0 border-b hairline glass z-30">
      <button onClick={() => setOpen(true)} className="p-2.5 rounded-xl surface active:scale-95 transition" aria-label="Menu"><Menu size={19}/></button>
      <button onClick={() => choose('chat')} className="font-semibold tracking-tight">m-agent</button>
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

    {/* Hamburger menu — personalized flat BranchedMenu: every option directly accessible */}
    <AnimatePresence>{open && <>
      <motion.div className="fixed inset-0 bg-black/45 backdrop-blur-[2px] z-40 md:hidden"
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setOpen(false)}/>
      <motion.aside initial={{ x: lang === 'fa' ? '100%' : '-100%' }} animate={{ x: 0 }}
        exit={{ x: lang === 'fa' ? '100%' : '-100%' }}
        transition={{ type: 'spring', damping: 28, stiffness: 280 }}
        className="fixed top-0 bottom-0 start-0 w-[82vw] max-w-[330px] z-50 md:hidden safe-top px-4 py-5 overflow-y-auto no-scrollbar"
        style={{ background: 'var(--bg)' }}>
        <div className="flex items-center justify-between gap-2 mb-1">
          <div className="min-w-0">
            <div className="font-semibold tracking-tight text-base leading-tight">m-agent</div>
            <div className="tracking-lux muted text-[10px] mt-0.5">
              {lang === 'fa' ? 'فضای کاری مستقل' : 'autonomous workspace'}
            </div>
          </div>
          <button onClick={() => setOpen(false)} className="p-2 rounded-xl surface" aria-label={tr('close')}><X size={17}/></button>
        </div>

        <BranchedMenu
          flat
          items={([
            {
              label: lang === 'fa' ? 'گفتگوها' : 'Chats',
              children: [
                { value: 'new-chat', label: tr('newChat'), icon: React.createElement(Plus, { size: 14 }) },
                ...conversations.map(c => ({
                  value: `conv:${c.id}`,
                  label: c.title,
                  icon: React.createElement(MessageSquare, { size: 14 }),
                  trailing: (
                    <span role="button" tabIndex={0}
                      aria-label={`${lang === 'fa' ? 'حذف گفتگو' : 'Delete conversation'}: ${c.title}`}
                      title={lang === 'fa' ? 'حذف گفتگو' : 'Delete conversation'}
                      className="inline-flex items-center justify-center rounded-lg p-1.5 muted hover:text-rose hover:bg-rose/10 focus-visible:[outline:1px_solid_var(--accent)] transition"
                      onClick={e => { e.stopPropagation(); deleteConversation(c.id) }}
                      onKeyDown={e => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault(); e.stopPropagation(); deleteConversation(c.id)
                        }
                      }}>
                      <Trash2 size={13}/>
                    </span>
                  ),
                })),
              ],
            },
            ...groups.map(g => ({
              label: g.label === 'core' ? (lang === 'fa' ? 'اصلی' : 'Core')
                : g.label === 'workspace' ? (lang === 'fa' ? 'فضای کار' : 'Workspace')
                : (lang === 'fa' ? 'سامانه' : 'System'),
              children: g.keys.filter(k => k !== 'logs').map(k => ({
                value: k,
                label: t(lang, k),
                icon: React.createElement(icons[k], { size: 15 }),
                trailing: k === 'providers' && (health?.providers ?? 0) > 0
                  ? <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-black/15 dark:bg-black/15 muted">
                      {health.providers}</span>
                  : undefined,
              })),
            })),
          ] as BranchedMenuItem[])}
          defaultActive={activeConvId ? `conv:${activeConvId}` : active}
          onSelect={async v => {
            if (v === 'new-chat') { newConversation(); choose('chat') }
            else if (v.startsWith('conv:')) { await openConversation(v.slice(5)); choose('chat') }
            else choose(v as NavKey)
          }}
          color={theme === 'dark' ? '#ECEEF2' : '#1B1E24'}
          accentColor={theme === 'dark' ? '#7EC9FF' : '#2852F5'}
          lineColor={theme === 'dark' ? '#3A4250' : '#C9D0DA'}
          width={272}
          rowHeight={34}
          indent={26}
          trunk={9}
          radius={8}
          lineWidth={1.4}
          fontSize={13}
          className="mt-2"
        />

        <div className="flex gap-2 pt-3 mt-2 border-t hairline">
          <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            className="flex-1 py-2 rounded-xl surface text-xs flex items-center justify-center gap-1.5">
            {theme === 'dark' ? <Sun size={14}/> : <Moon size={14}/>}
            {theme === 'dark' ? tr('light') : tr('dark')}
          </button>
          <button onClick={() => setLang(lang === 'fa' ? 'en' : 'fa')}
            className="flex-1 py-2 rounded-xl surface text-xs flex items-center justify-center gap-1.5">
            <Languages size={14}/>{tr('language')}
          </button>
        </div>
        <div className="flex items-center justify-between px-2 pt-3 text-[10px] muted">
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full" style={{ background: health?.status === 'ok' ? 'var(--ok)' : 'var(--warn)' }} />
            {health?.status === 'ok' ? 'Local OK' : 'Starting'}
          </span>
          <span>127.0.0.1</span>
        </div>
        <button onClick={() => choose('logs')}
          className="mt-3 w-full flex items-center justify-center gap-2 py-2.5 rounded-xl surface text-xs font-medium muted hover:border-copper/40 transition">
          <ScrollText size={14}/>{t(lang, 'backendLogs')}
        </button>
      </motion.aside>
    </>}</AnimatePresence>
  </>
}
