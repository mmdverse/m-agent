import { describe, it, expect } from 'vitest';

const enabled = process.env.M_AGENT_EXTERNAL_NETWORK_TESTS === '1';
const target = process.env.M_AGENT_EXTERNAL_NETWORK_URL || 'https://example.com';

describe.skipIf(!enabled)('external network (explicitly enabled only)', () => {
  it('reaches an external endpoint and observes a real HTTP status', async () => {
    const res = await fetch(target, { signal: AbortSignal.timeout(10000) });
    expect(res.status).toBeGreaterThan(0);
    expect(res.status).toBeLessThan(600);
  });
});
