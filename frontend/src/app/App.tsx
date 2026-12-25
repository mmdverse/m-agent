import React, { useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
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

const Inner: React.FC = () => {
  const [nav, setNav] = useState<NavKey>('chat')
  const pages: Record<NavKey, React.ReactNode> = {
    chat: <ChatPage/>, operations: <OperationsPage/>, infrastructure: <InfrastructurePage/>,
    studio: <StudioPage/>, diagnostics: <DiagnosticsPage/>, projects: <ProjectsPage/>, agents: <AgentsPage/>,
    providers: <ProvidersPage/>, browser: <BrowserPage/>, mcp: <MCPPage/>,
    skills: <SkillsPage/>, files: <FilesPage/>, memory: <MemoryPage/>, settings: <SettingsPage/>,
  }
  return <AppShell active={nav} onSelect={setNav}>
    <AnimatePresence mode="wait">
      <motion.div key={nav} initial={{opacity:0, y:8}} animate={{opacity:1, y:0}} exit={{opacity:0, y:-4}}
        transition={{duration:.18}} className="h-full">{pages[nav]}</motion.div>
    </AnimatePresence>
  </AppShell>
}
export const App: React.FC = () => <AppProvider><Inner/></AppProvider>
