import { describe, expect, it } from 'vitest';
import { DictationSession, composeDictated, type DictationLine } from './dictate';

describe('composeDictated — cursor-anchored draft composition', () => {
  it('empty draft: dictated text replaces the anchor', () => {
    expect(composeDictated('', '', 'سلام دنیا')).toBe('سلام دنیا');
  });

  it('inserts with a single space between base and dictated text', () => {
    expect(composeDictated('متن قبلی', '', 'سلام')).toBe('متن قبلی سلام');
  });

  it('does not double-space when the base already ends with whitespace', () => {
    expect(composeDictated('متن قبلی ', '', 'سلام')).toBe('متن قبلی سلام');
    expect(composeDictated('متن قبلی\n', '', 'سلام')).toBe('متن قبلی\nسلام');
  });

  it('keeps the text after the cursor', () => {
    expect(composeDictated('قبل', ' بعد', 'وسط')).toBe('قبل وسط بعد');
    expect(composeDictated('قبل', 'بعد', 'وسط')).toBe('قبل وسطبعد'.replace('وسطبعد', 'وسط بعد'));
  });

  it('no dictated text → draft restored verbatim', () => {
    expect(composeDictated('قبل ', ' بعد', '')).toBe('قبل  بعد');
  });
});

function line(l: DictationLine): DictationLine {
  return l;
}

describe('DictationSession — live line handling', () => {
  it('joins committed + partial with one space', () => {
    const s = new DictationSession();
    const seen: string[] = [];
    s.onLive = t => seen.push(t);
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(
      line({ committed: 'سلام.', partial: 'امروز' }));
    expect(s.liveText).toBe('سلام. امروز');
    expect(seen).toEqual(['سلام. امروز']);
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(
      line({ committed: 'سلام.', partial: 'امروز جمعه است.' }));
    expect(s.liveText).toBe('سلام. امروز جمعه است.');
  });

  it('partial-only and committed-only lines', () => {
    const s = new DictationSession();
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(line({ partial: 'سلام' }));
    expect(s.liveText).toBe('سلام');
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(line({ committed: 'سلام.' }));
    expect(s.liveText).toBe('سلام.');
  });

  it('reset ack clears live text only while a press is active', () => {
    const s = new DictationSession();
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(line({ partial: 'قدیمی' }));
    s.active = true;
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(line({ reset: true }));
    expect(s.liveText).toBe('');
    // idle between presses: nothing flows, but a stray line is harmless (kept)
    s.active = false;
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(line({ partial: 'جدید' }));
    expect(s.liveText).toBe('جدید');
  });

  it('drops stale lines between press start and the reset ack', () => {
    const s = new DictationSession();
    const seen: string[] = [];
    s.onLive = t => seen.push(t);
    const h = (l: DictationLine) => (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(l);
    s.active = true;
    (s as unknown as { awaitingReset: boolean }).awaitingReset = true;   // begin() sent reset
    h(line({ committed: 'مطمح قبلی' }));
    expect(s.liveText).toBe('');                                        // stale → dropped
    h(line({ reset: true }));
    h(line({ partial: 'سلام' }));
    expect(s.liveText).toBe('سلام');
    expect(seen).toEqual(['', 'سلام']);
  });

  it('error lines surface through onWsDead', () => {
    const s = new DictationSession();
    let dead = '';
    s.onWsDead = d => { dead = d; };
    (s as unknown as { handleLine: (l: DictationLine) => void }).handleLine(
      line({ error: 'stt-unavailable', detail: 'models missing' }));
    expect(dead).toBe('models missing');
  });

  it('opAndWait resolves null when the wire is dead (timeout)', async () => {
    const s = new DictationSession();
    const opAndWait = (s as unknown as { opAndWait: (json: string, ms: number) => Promise<DictationLine | null> })
      .opAndWait.bind(s);
    const started = Date.now();
    const out = await opAndWait(JSON.stringify({ op: 'end' }), 30);
    expect(out).toBeNull();
    expect(Date.now() - started).toBeGreaterThanOrEqual(20);
  });
});
