import { describe, expect, it } from 'vitest'
import { composeRichPhrases, extractSignals, toolLabel } from './taskText'

describe('rich chat orb phrases', () => {
  it('harvests files, domains, metrics and headings from prose', () => {
    const signals = extractSignals('## Report\nSee report.docx and https://example.org/news for 3 results.\n- Final summary')
    expect(signals).toContain('Report')
    expect(signals).toContain('report.docx')
    expect(signals).toContain('example.org/news')
    expect(signals).toContain('3 results')
    expect(signals).toContain('Final summary')
  })

  it('normalises tool names', () => {
    expect(toolLabel('web_search')).toBe('WEB SEARCH')
    expect(toolLabel('tools.execute_terminal')).toBe('EXECUTE TERMINAL')
  })

  it('uses the request, titles, tools, events, reasoning and answer — not just titles', () => {
    const phrases = composeRichPhrases({
      messages: [{ id: '1', role: 'user', content: 'آخرین اخبار هوش مصنوعی را بیاور', created_at: '' }],
      segments: [{ seq: 1, kind: 'tool_call', status: 'ok', title: 'جستجوی وب', tool: 'web_search' }],
      events: [{ id: 'e', type: 'tool', status: 'ok', tool: 'fetch_url', message: 'Fetched 5 results', timestamp: '' }],
      reasoningText: 'must verify the sources and compare publication dates',
      streamText: '## خلاصه\nنتیجه جستجو در report.md ذخیره شد.',
      status: 'در حال اندیشه',
      model: 'auto',
      lang: 'fa',
    })
    const joined = phrases.join(' | ')
    expect(joined).toContain('آخرین اخبار هوش مصنوعی')
    expect(joined).toContain('جستجوی وب')
    expect(joined).toContain('WEB SEARCH')
    expect(joined).toContain('FETCH URL')
    expect(joined).toContain('5 results')
    expect(joined).toContain('report.md')
    expect(joined).toContain('در حال اندیشه')
    expect(joined).not.toContain('AUTO')
    expect(phrases.length).toBeGreaterThan(5)
  })
})
