import { describe, expect, it } from 'vitest'
import { fenceAwareParagraphs, nextRhythmAt, renderWindow, splitStablePrefix } from '../src/services/markdownStream'

describe('fence-aware paragraphs (C-3)', () => {
  it('splits on blank lines', () => {
    expect(fenceAwareParagraphs('a\n\nb\n\nc')).toEqual(['a\n\n', 'b\n\n', 'c'])
  })

  it('never splits inside an unclosed fenced code block', () => {
    const text = 'intro\n\n```py\nline1\n\nline2\n\nline3\n```\n\nafter'
    const parts = fenceAwareParagraphs(text)
    // the whole fenced block (with its internal blank lines) stays ONE paragraph
    expect(parts.some(p => p.includes('```py') && p.includes('line3'))).toBe(true)
    expect(parts[parts.length - 1]).toBe('after')
  })

  it('treats an unclosed fence (still streaming) as one growing paragraph', () => {
    const text = 'intro\n\n```js\nconst a = 1;\n\nconst b = 2;'
    const parts = fenceAwareParagraphs(text)
    expect(parts.length).toBe(2)
    expect(parts[1].startsWith('```js')).toBe(true)
  })
})

describe('stable prefix + active tail', () => {
  it('keeps complete paragraphs stable and the last one as the tail', () => {
    const { stable, tail } = splitStablePrefix('para1\n\npara2\n\npara3 growing')
    expect(stable).toBe('para1\n\npara2\n\n')
    expect(tail).toBe('para3 growing')
  })

  it('single growing paragraph: everything is tail, stable empty', () => {
    const { stable, tail } = splitStablePrefix('only one paragraph')
    expect(stable).toBe('')
    expect(tail).toBe('only one paragraph')
  })

  it('empty text is empty', () => {
    expect(splitStablePrefix('')).toEqual({ stable: '', tail: '' })
  })

  it('stable prefix is fence-safe: re-joining must reproduce the original text', () => {
    const text = 'a\n\n```py\nx\n\ny\n```\n\nc tail'
    const { stable, tail } = splitStablePrefix(text)
    expect(stable + tail).toBe(text)
  })
})

describe('bounded render window', () => {
  const many = (n: number) => Array.from({ length: n }, (_, i) => `p${i}`)

  it('short answers render everything', () => {
    const w = renderWindow(many(10))
    expect(w.hidden).toBe(0)
    expect(w.visible.length).toBe(10)
  })

  it('long answers keep only the last keep paragraphs while streaming', () => {
    const w = renderWindow(many(60), 40, 24)
    expect(w.hidden).toBe(36)
    expect(w.visible.length).toBe(24)
    expect(w.visible[0]).toBe('p36')
    expect(w.visible[23]).toBe('p59')
  })
})

describe('parse rhythm gate', () => {
  it('allows immediately when the rhythm elapsed', () => {
    expect(nextRhythmAt(1000, 850, 100)).toEqual({ allow: true, waitMs: 0 })
  })

  it('defers with a positive wait inside the rhythm window', () => {
    const g = nextRhythmAt(1000, 970, 100)
    expect(g.allow).toBe(false)
    expect(g.waitMs).toBe(70) // ms - elapsed: the remainder of the rhythm window
  })
})
