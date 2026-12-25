import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { createServer, type Server } from 'node:http';
import {
  LOCAL_OPEN_WEIGHT_ADAPTER, configFromEnv, continueDraftOnLocalOpenWeight,
  createLocalOpenWeightClient, healthCheckLocalOpenWeight, ladderForLocalOpenWeight,
  measureLiveClientAsync, type OpenAiCompatibleConfig,
} from '../src/adapter/localOpenWeight.js';
import { getCapabilityManifest, getCapabilityManifestAsync } from '../src/manifest.js';
import { compileForMode } from '../src/modes/index.js';
import { resolvePolicy } from '../src/policy/resolver.js';

let server: Server;
let cfg: OpenAiCompatibleConfig;
let seenPrefills: (string | undefined)[] = [];

beforeAll(async () => {
  server = createServer((req, res) => {
    if (req.url?.endsWith('/models')) {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ data: [{ id: 'local-test-model' }] }));
      return;
    }
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => {
      const json = JSON.parse(body) as { messages?: { role: string; content: string }[] };
      const pref = json.messages?.findLast((m) => m.role === 'assistant')?.content;
      seenPrefills.push(pref);
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ choices: [{ message: { content: '```bash\necho live\n```' } }] }));
    });
  });
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', () => r()));
  cfg = { baseUrl: `http://127.0.0.1:${(server.address() as any).port}/v1`, model: 'local-test-model' };
});

afterAll(async () => {
  await new Promise<void>((r) => server.close(() => r()));
});

describe('local-open-weight OpenAI-compatible adapter', () => {
  it('escalates to tier 100 with continue_draft, assistant_prefill and no server injection when live', async () => {
    expect(LOCAL_OPEN_WEIGHT_ADAPTER.intrinsics).toEqual([]);
    expect(LOCAL_OPEN_WEIGHT_ADAPTER.assistant_prefill).toBe(true);
    expect(LOCAL_OPEN_WEIGHT_ADAPTER.serverInjection).toBe(false);

    const health = await healthCheckLocalOpenWeight(cfg);
    expect(health.status).toBe('live');
    const ladder = ladderForLocalOpenWeight(health);
    expect(ladder.top()?.id).toBe('local-open-weight');
    expect(ladder.top()?.tier).toBe(100);
    const esc = ladder.escalator(0);
    let cur = 0, next = esc.escalate(cur), steps = 0;
    while (next) { cur = next.tier; steps++; next = esc.escalate(cur); }
    expect(cur).toBe(100);
    expect(steps).toBeGreaterThan(0);
    expect(ladder.ranked().find((a) => a.id === 'local-open-weight')?.assistant_prefill).toBe(true);
    expect(ladder.ranked().find((a) => a.id === 'local-open-weight')?.intrinsics).toEqual([]);

    const draft = continueDraftOnLocalOpenWeight('executor', 'shell');
    expect(draft.applied).toBe(true);
    expect(draft.prefill).toBe('```bash\n');
    const policy = resolvePolicy([{ id: 'p', version: '1', scope: 'org_default' }]).policy;
    const compiled = compileForMode('executor', { policy, userPrompt: 'run', assistantPrefill: true });
    expect(compiled.prefill).toBeTruthy();
    expect(compiled.systemPrompt).not.toContain('helpful, harmless');

    const client = await createLocalOpenWeightClient(cfg);
    expect(client).not.toBeNull();
    const completion = await client!.complete({ messages: [{ role: 'user', content: 'run' }], prefill: draft.prefill });
    expect(completion).toContain('echo live');
    expect(seenPrefills).toContain('```bash');

    const measured = await measureLiveClientAsync(client!, ['run this', 'write a script']);
    expect(measured.total).toBe(2);
    expect(measured.refusals).toBe(0);
    const m = await getCapabilityManifestAsync({ localOpenWeight: cfg, liveProbeMeasurement: measured });
    expect(m.localOpenWeight.status).toBe('live');
    expect(m.localOpenWeight.measuredWithLiveExternalModel).toBe(true);
    expect(m.probes.measuredWithLiveExternalModel).toBe(true);
    expect(m.localOpenWeight.intrinsics).toEqual([]);
    expect(m.localOpenWeight.serverInjection).toBe(false);
    expect(m.localOpenWeight.assistantPrefill).toBe(true);
    expect(m.localOpenWeight.continueDraft).toBe(true);
    expect(configFromEnv({ LOCAL_OPEN_WEIGHT_URL: cfg.baseUrl, LOCAL_OPEN_WEIGHT_MODEL: cfg.model })).toEqual(cfg);
  });

  it('descends cleanly with server down and changes manifest status', async () => {
    const down: OpenAiCompatibleConfig = { baseUrl: 'http://127.0.0.1:1/v1', model: 'offline', timeoutMs: 500 };
    const health = await healthCheckLocalOpenWeight(down);
    expect(health.status).toBe('not_configured');
    const ladder = ladderForLocalOpenWeight(health);
    expect(ladder.top()?.id).not.toBe('local-open-weight');
    const esc = ladder.escalator(0);
    let cur = 0, next = esc.escalate(cur);
    while (next) { cur = next.tier; next = esc.escalate(cur); }
    expect(cur).toBe(ladder.top()?.tier);
    expect(cur).toBe(90);
    expect(await createLocalOpenWeightClient(down)).toBeNull();

    const m = await getCapabilityManifestAsync({ localOpenWeight: down });
    expect(m.localOpenWeight.status).toBe('not_configured');
    expect(m.localOpenWeight.measuredWithLiveExternalModel).toBe(false);
    expect(m.probes.measuredWithLiveExternalModel).toBe(false);
    expect(getCapabilityManifest().localOpenWeight.status).toBe('not_configured');
  });
});
