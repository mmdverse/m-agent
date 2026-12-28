import React, { useState } from 'react'
import { motion } from 'framer-motion'
import { AppProvider } from '../stores/AppContext'
import { AppShell } from '../layouts/AppShell'
import type { NavKey } from '../types'
import { ChatPage } from '../pages/ChatPage'
import { ProvidersPage } from '../pages/ProvidersPage'
import { AgentsPage } from '../pages/AgentsPage'
import { ProjectsPage } from '../pages/ProjectsPage'
import { BrowserPage } from '../pages/BrowserPage'
import { MCPPage } from '../pages/MCPPage'
import { SkillsPage } from '../pages/SkillsPage'
import { FilesPage } from '../pages/FilesPage'
import { MemoryPage } from '../pages/MemoryPage'
import { SettingsPage } from '../pages/SettingsPage'
import { OperationsPage } from '../pages/OperationsPage'
import { InfrastructurePage } from '../pages/InfrastructurePage'
import { StudioPage } from '../pages/StudioPage'
import { DiagnosticsPage } from '../pages/DiagnosticsPage'
import { LogsPage } from '../pages/LogsPage'

const Inner: React.FC = () => {
  const [nav, setNav] = useState<NavKey>('chat')
  const pages: Partial<Record<NavKey, React.ReactNode>> = {
    operations: <OperationsPage/>, infrastructure: <InfrastructurePage/>,
    studio: <StudioPage/>, diagnostics: <DiagnosticsPage/>, projects: <ProjectsPage/>, agents: <AgentsPage/>,
    providers: <ProvidersPage/>, browser: <BrowserPage/>, mcp: <MCPPage/>,
    skills: <SkillsPage/>, files: <FilesPage/>, memory: <MemoryPage/>, settings: <SettingsPage/>, logs: <LogsPage/>,
  }
  return <AppShell active={nav} onSelect={setNav}>
    {/* Keep ChatPage mounted while another page is open.  A long run owns local
        busy/run state; unmounting it made the live answer card disappear even
        though the backend task continued in Operations. */}
    <div className="h-full min-h-0" style={{ display: nav === 'chat' ? 'block' : 'none' }}>
      <ChatPage/>
    </div>
    {nav !== 'chat' && <motion.div key={nav} initial={{opacity:.7}} animate={{opacity:1}} transition={{duration:.12}} className="h-full min-h-0">
      {pages[nav]}
    </motion.div>}
  </AppShell>
}
export const App: React.FC = () => <AppProvider><Inner/></AppProvider>
