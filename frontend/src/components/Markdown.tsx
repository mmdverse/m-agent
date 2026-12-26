import React, { useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Copy, Check } from 'lucide-react'

const CodeBlock: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [copied, setCopied] = useState(false)
  const text = React.Children.toArray(children).map(c =>
    typeof c === 'string' ? c : (c as any)?.props?.children ?? '').join('')
  return <div className="relative group">
    <pre>{children}</pre>
    {text && <button onClick={() => {
      navigator.clipboard?.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1500)
    }} aria-label="Copy code"
      className="absolute top-2 end-2 p-1.5 rounded-lg surface opacity-0 sm:opacity-60 group-hover:opacity-100 transition hover:border-copper/60">
      {copied ? <Check size={13} style={{ color: 'var(--ok)' }}/> : <Copy size={13}/>}
    </button>}
  </div>
}

// Stable plugin/component references avoid rebuilding the Markdown pipeline on every token.
const REMARK_PLUGINS = [remarkGfm]
const MD_COMPONENTS = {
  a: ({ href, children }: any) => <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>,
  pre: ({ children }: any) => <CodeBlock>{children}</CodeBlock>,
}

export const Markdown: React.FC<{ content: string }> = React.memo(({ content }) => (
  <div className="prose-agent text-sm md:text-[15px]">
    <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={MD_COMPONENTS}>{content}</ReactMarkdown>
  </div>
))
