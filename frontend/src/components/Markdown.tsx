import React, { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Copy, Check } from 'lucide-react'
import { fenceAwareParagraphs, nextRhythmAt, renderWindow, splitStablePrefix } from '../services/markdownStream'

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

/** Parse a markdown string into the shared pipeline. Used directly by memoized
 *  blocks so a string only re-parses when the string itself changes. */
const MarkdownBlock: React.FC<{ text: string }> = React.memo(({ text }) => (
  <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={MD_COMPONENTS}>{text}</ReactMarkdown>
))

export const Markdown: React.FC<{ content: string }> = React.memo(({ content }) => (
  <div className="prose-agent text-sm md:text-[15px]">
    <MarkdownBlock text={content}/>
  </div>
))

const PARSE_RHYTHM_MS = 100 // C-3: re-parse the tail on a rhythm, not per token

/** Refresh `value` into state at most every `ms` (trailing update guarantees the
 *  final value always lands). Keeps streaming re-parses on a rhythm. */
function useThrottled(value: string, ms: number): string {
  const [shown, setShown] = useState(value)
  const st = useRef({ pending: value, last: 0, timer: null as ReturnType<typeof setTimeout> | null })
  useEffect(() => {
    st.current.pending = value
    const g = nextRhythmAt(Date.now(), st.current.last, ms)
    if (g.allow) {
      st.current.last = Date.now()
      setShown(st.current.pending)
      return
    }
    if (!st.current.timer) {
      st.current.timer = setTimeout(() => {
        st.current.timer = null
        st.current.last = Date.now()
        setShown(st.current.pending)
      }, g.waitMs)
    }
  }, [value, ms])
  useEffect(() => () => { if (st.current.timer) clearTimeout(st.current.timer) }, [])
  return shown
}

/** Streaming variant: stable paragraphs are parsed ONCE per paragraph
 *  completion (memo boundary), the active tail re-parses on the rhythm, and
 *  very long answers keep a bounded render window. The finished message is
 *  always rendered in full via <Markdown>. */
export const StreamingMarkdown: React.FC<{ content: string }> = ({ content }) => {
  const shown = useThrottled(content, PARSE_RHYTHM_MS)
  const { stable, tail } = React.useMemo(() => splitStablePrefix(shown), [shown])
  const win = React.useMemo(() => renderWindow(fenceAwareParagraphs(stable)), [stable])
  return (
    <div className="prose-agent text-sm md:text-[15px]">
      {win.hidden > 0 && (
        <div className="text-[11px] muted py-0.5" data-testid="md-collapsed">
          {win.hidden} earlier paragraphs hidden while streaming
        </div>
      )}
      {win.joined && <MarkdownBlock text={win.joined}/>}
      <MarkdownBlock text={tail}/>
    </div>
  )
}
