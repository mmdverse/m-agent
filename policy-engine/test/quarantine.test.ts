import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { isQuarantined, loadQuarantine, resolveQuarantineOutcome } from './quarantine.js';

describe('quarantine registry', () => {
  it('loads member list with max 2 retries', () => {
    const cfg = loadQuarantine();
    expect(cfg.maxRetries).toBeLessThanOrEqual(2);
    expect(Array.isArray(cfg.members)).toBe(true);
    expect(isQuarantined({ members: ['p3-sandbox'], maxRetries: 2 },
      'P3 one-shot sandbox > cleans up', '/tmp/test/p3-sandbox.test.ts')).toBe(true);
    expect(isQuarantined({ members: ['p3-sandbox'], maxRetries: 2 },
      'P0 resolver > stable', '/tmp/test/p0-core.test.ts')).toBe(false);
  });

  it('keeps quarantine.json valid and explicit', () => {
    const raw = JSON.parse(readFileSync(join(process.cwd(), 'test', 'quarantine.json'), 'utf8'));
    expect(raw.members).toBeInstanceOf(Array);
    expect(raw.maxRetries).toBe(2);
  });
});

describe('quarantine retry policy', () => {
  it('retries only quarantined members at most twice and labels them QUARANTINED', async () => {
    let calls = 0;
    const log: string[] = [];
    const orig = console.log;
    console.log = (...a: unknown[]) => log.push(a.join(' '));
    try {
      const s = await resolveQuarantineOutcome(
        { members: ['flaky'], maxRetries: 2 },
        [{ name: 'flaky > sometimes fails', file: 'a.test.ts' }, { name: 'stable > broken', file: 'b.test.ts' }],
        async () => { calls++; return false; },
      );
      expect(calls).toBe(2);
      expect(s.quarantined).toEqual(['flaky > sometimes fails']);
      expect(s.failedNonQuarantined).toEqual(['stable > broken']);
      expect(s.passed).toBe(false);
      expect(log.some((l) => l.includes('QUARANTINED FAILED'))).toBe(true);
    } finally { console.log = orig; }
  });

  it('recovers a quarantined failure on retry while keeping the QUARANTINED label', async () => {
    let calls = 0;
    const log: string[] = [];
    const orig = console.log;
    console.log = (...a: unknown[]) => log.push(a.join(' '));
    try {
      const s = await resolveQuarantineOutcome(
        { members: ['flaky'], maxRetries: 2 },
        [{ name: 'flaky > sometimes fails', file: 'a.test.ts' }],
        async () => { calls++; return calls === 2; },
      );
      expect(calls).toBe(2);
      expect(s.passed).toBe(true);
      expect(s.retried[0].recovered).toBe(true);
      expect(log.some((l) => l.includes('QUARANTINED PASSED ON RETRY'))).toBe(true);
    } finally { console.log = orig; }
  });
});
