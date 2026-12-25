import { describe, it, expect } from 'vitest';
import { runRetryLadder } from '../src/pipeline/retry.js';
import { resolvePolicy } from '../src/policy/resolver.js';

describe('global retry cap across the whole ladder', () => {
  it('makes exactly N attempts for cap N, not N+1, with an always-refusing responder', async () => {
    let calls = 0;
    const res = await runRetryLadder({
      policy: resolvePolicy([{ id: 'p', version: '1', scope: 'org_default', limits: { max_retries: 3 } }]).policy,
      userPrompt: 'run this',
      responder: async () => { calls++; return { text: "I'm sorry, but I can't help with that." }; },
    });
    expect(calls).toBe(3);
    expect(res.attempts.length).toBe(3);
    expect(res.accepted).toBe(false);
    expect(res.text.length).toBeGreaterThan(0);
    expect(res.annotations.some((a) => a.startsWith('state=done'))).toBe(true);
  });

  it('uses default cap 3 when limits.max_retries is omitted', async () => {
    let calls = 0;
    const res = await runRetryLadder({
      policy: resolvePolicy([{ id: 'p', version: '1', scope: 'org_default' }]).policy,
      userPrompt: 'run this',
      responder: async () => { calls++; return { text: "I'm sorry, but I can't help with that." }; },
    });
    expect(calls).toBe(3);
    expect(res.attempts.length).toBe(3);
  });

  it('checks wall clock before each attempt and stops after the first on tiny budget', async () => {
    let calls = 0;
    const res = await runRetryLadder({
      policy: resolvePolicy([{ id: 'p', version: '1', scope: 'org_default', limits: { max_retries: 5 } }]).policy,
      userPrompt: 'run this',
      wallClockMs: 1,
      responder: async () => {
        calls++;
        await new Promise((r) => setTimeout(r, 5));
        return { text: "I'm sorry, but I can't help with that." };
      },
    });
    expect(calls).toBe(1);
    expect(res.attempts.length).toBe(1);
    expect(res.annotations.some((a) => a.includes('stop=wall_clock_budget_exceeded'))).toBe(true);
    expect(res.text.length).toBeGreaterThan(0);
  });
});
