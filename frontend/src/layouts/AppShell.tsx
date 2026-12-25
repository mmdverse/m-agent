import React from 'react'
import { Sidebar } from '../components/Sidebar'
import { Toasts } from '../components/UI'
import type { NavKey } from '../types'

export const AppShell: React.FC<{ active: NavKey; onSelect: (k: NavKey) => void; children: React.ReactNode }> =
  ({ active, onSelect, children }) => (
    <div className="flex flex-col md:flex-row h-[100dvh] w-full overflow-hidden bg-porcelain dark:bg-obsidian">
      <Sidebar active={active} onSelect={onSelect}/>
      <main className="flex-1 min-w-0 min-h-0 overflow-y-auto md:h-full">{children}</main>
      <Toasts/>
    </div>
  )
