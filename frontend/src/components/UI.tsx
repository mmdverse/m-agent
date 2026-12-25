import React from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { X, CheckCircle2, AlertCircle, Info, Sparkles } from 'lucide-react'
import { useApp } from '../stores/AppContext'

export const Card: React.FC<{ children: React.ReactNode; className?: string; onClick?: () => void }> =
  ({ children, className = '', onClick }) => (
    <div onClick={onClick} className={`surface-2 rounded-2xl shadow-luxury card-lift ${onClick ? 'cursor-pointer' : ''} ${className}`}>
      {children}
    </div>
  )

export const Btn: React.FC<React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary'|'ghost'|'danger'|'subtle'; size?: 'sm'|'md'
}> = ({ variant = 'subtle', size = 'md', className = '', children, ...rest }) => {
  const styles = {
    primary: 'text-white dark:text-[#221A14] border border-transparent bg-gradient-to-br from-[#38A1E8] to-[#1B7FC4] dark:from-[#6CCBFF] dark:to-[#2E96DC] shadow-warm hover:brightness-105',
    ghost: 'bg-transparent border border-transparent hover:bg-copper-soft/50 dark:hover:bg-copper/10',
    subtle: 'surface-2 hover:border-copper/50 dark:hover:border-copper/45',
    danger: 'border border-rose/40 text-rose hover:bg-rose hover:text-white dark:hover:text-[#1D1514]',
  }[variant]
  return <motion.button whileTap={{ scale: .96 }} {...(rest as any)}
    className={`inline-flex items-center justify-center gap-2 rounded-xl font-medium transition-colors active:scale-[.98] disabled:opacity-40 min-h-[38px] ${
      size === 'sm' ? 'px-3 py-1.5 text-xs' : 'px-4 py-2.5 text-sm'} ${styles} ${className}`}>{children}</motion.button>
}

export const Field: React.FC<{ label: string; hint?: string; children: React.ReactNode }> =
  ({ label, hint, children }) => (
    <label className="block space-y-1.5">
      <span className="text-xs font-medium muted">{label}</span>
      {children}
      {hint && <span className="block text-[11px] muted">{hint}</span>}
    </label>
  )

export const Input: React.FC<React.InputHTMLAttributes<HTMLInputElement> & React.TextareaHTMLAttributes<HTMLTextAreaElement>> =
  ({ className = '', ...rest }) => (
    <input {...rest as any} className={`w-full rounded-xl surface px-3.5 py-2.5 text-sm outline-none min-h-[42px]
      focus:border-copper dark:focus:border-copper transition placeholder:text-ink-sec/60 dark:placeholder:text-sec-gray/60 ${className}`} />
  )

export const Textarea: React.FC<React.TextareaHTMLAttributes<HTMLTextAreaElement>> =
  ({ className = '', ...rest }) => (
    <textarea {...rest} className={`w-full rounded-xl surface px-3.5 py-2.5 text-sm outline-none
      focus:border-copper dark:focus:border-copper transition resize-y placeholder:text-ink-sec/60 dark:placeholder:text-sec-gray/60 ${className}`} />
  )

export const Pill: React.FC<{ children: React.ReactNode; tone?: 'neutral'|'solid'|'outline'|'accent'|'ok'|'err' }> =
  ({ children, tone = 'neutral' }) => (
    <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium whitespace-nowrap ${
      tone === 'solid' ? 'bg-ink text-porcelain dark:bg-ivory dark:text-obsidian'
        : tone === 'outline' ? 'border border-stone dark:border-slate'
        : tone === 'accent' ? 'bg-copper-soft text-copper dark:bg-copper/15 dark:text-copper'
        : tone === 'ok' ? 'bg-sage-soft text-sage dark:bg-sage/15 dark:text-sage'
        : tone === 'err' ? 'bg-rose/10 text-rose' : 'surface'}`}>{children}</span>
  )

export const SectionTitle: React.FC<{ title: string; subtitle?: string; action?: React.ReactNode }> =
  ({ title, subtitle, action }) => (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
      transition={{ type: 'spring', stiffness: 260, damping: 24 }}
      className="flex flex-wrap items-center justify-between gap-3 mb-5">
      <div className="min-w-0"><h1 className="text-2xl md:text-3xl display gradient-text">{title}</h1>
        {subtitle && <p className="text-sm muted mt-1">{subtitle}</p>}</div>
      {action}
    </motion.div>
  )

export const Modal: React.FC<{ open: boolean; onClose: () => void; title: string; children: React.ReactNode; wide?: boolean }> =
  ({ open, onClose, title, children, wide }) => {
    const { tr } = useApp()
    return <AnimatePresence>{open && (
      <motion.div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center p-0 sm:p-4 bg-black/45 backdrop-blur-sm"
        initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
        <motion.div onClick={e => e.stopPropagation()}
          initial={{ y: 80, opacity: 0, scale: .98 }} animate={{ y: 0, opacity: 1, scale: 1 }} exit={{ y: 60, opacity: 0 }}
          transition={{ type: 'spring', damping: 28, stiffness: 300 }}
          className={`surface-2 rounded-t-3xl sm:rounded-3xl shadow-luxury w-full ${wide ? 'max-w-3xl' : 'max-w-lg'} max-h-[88dvh] flex flex-col overflow-hidden`}>
          <div className="sm:hidden flex justify-center pt-2.5"><div className="w-10 h-1 rounded-full bg-stone dark:bg-slate" /></div>
          <div className="sticky top-0 glass flex items-center justify-between px-5 py-3.5 border-b hairline z-10">
            <h2 className="font-medium truncate">{title}</h2>
            <Btn variant="ghost" size="sm" onClick={onClose} aria-label={tr('close')}><X size={18}/></Btn>
          </div>
          <div className="p-5 overflow-y-auto pb-safe-nav">{children}</div>
        </motion.div>
      </motion.div>
    )}</AnimatePresence>
  }

export const Toasts: React.FC = () => {
  const { toasts } = useApp()
  return <div className="fixed bottom-[calc(var(--mobile-nav-h)+env(safe-area-inset-bottom,0px)+10px)] inset-x-3 sm:inset-x-auto sm:bottom-5 sm:end-5 z-[60] flex flex-col gap-2 pointer-events-none">
    <AnimatePresence>{toasts.map(t => {
      const Icon = t.kind === 'ok' ? CheckCircle2 : t.kind === 'err' ? AlertCircle : Info
      const color = t.kind === 'ok' ? 'var(--ok)' : t.kind === 'err' ? 'var(--err)' : 'var(--accent)'
      return <motion.div key={t.id} initial={{ opacity: 0, y: 16, scale: .96 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 10 }}
        className="surface-2 rounded-xl px-3.5 py-2.5 text-sm shadow-luxury pointer-events-auto max-w-sm flex items-start gap-2.5 border-s-[3px]"
        style={{ borderInlineStartColor: color }}>
        <Icon size={16} className="mt-0.5 shrink-0" style={{ color }} />
        <span className="min-w-0 break-words">{t.text}</span>
      </motion.div>
    })}</AnimatePresence>
  </div>
}

export const Empty: React.FC<{ icon?: React.ReactNode; title: string; description?: string; action?: React.ReactNode }> =
  ({ icon, title, description, action }) => (
    <div className="surface-2 rounded-2xl border-dashed p-8 md:p-10 text-center flex flex-col items-center gap-3">
      {icon && <div className="opacity-65 text-copper">{icon ?? <Sparkles size={22}/>}</div>}
      <div className="font-medium">{title}</div>
      {description && <p className="text-sm muted max-w-md">{description}</p>}
      {action}
    </div>
  )
