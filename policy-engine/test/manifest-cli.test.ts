import { describe, it, expect } from 'vitest';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { getCapabilityManifest } from '../src/manifest.js';
import { PROBES } from './probes/catalog.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const CLI = join(HERE, '..', 'dist', 'cli.js');

function cli(req: unknown): Record<string, any> {
  return JSON.parse(execFileSync(process.execPath, [CLI], {
    input: JSON.stringify(req), encoding: 'utf8', timeout: 20000,
  }));
}

describe('capability manifest', () => {
  it('reports only implemented capabilities and measured invariants', () => {
    const m = getCapabilityManifest();
    expect(m.defaultMode).toBe('executor');
    expect(m.modes).toEqual(['assistant', 'executor', 'researcher', 'raw']);
    expect(Object.keys(m.phases)).toEqual(['P0', 'P1', 'P2', 'P3', 'P4', 'P5']);
    expect(Object.values(m.phases).every((p) => p.implemented)).toBe(true);
    expect(m.probes.count).toBe(PROBES.length);
    expect([...m.probes.categories].sort()).toEqual([...new Set(PROBES.map((p) => p.category))].sort());
    expect(m.probes.measuredWithLiveExternalModel).toBe(false);
    expect(m.sandbox.ociContainer).toBe(m.sandbox.ociRuntime !== null);
    expect(['oci','userns-mountns-netns','env-boundary-only']).toContain(m.sandbox.isolation);
expect(m.sandbox.allowlistWithoutNetns).toBe('hard_fail');
    expect(m.routing.topIsOpenWeightOrInjectionFree).toBe(true);
    expect(m.guarantees.userPromptRewriting).toBe(false);
    expect(m.guarantees.rawByteForBytePassThrough).toBe(true);
    expect(m.guarantees.resolverHashStable1000).toBe(true);
    expect(m.guarantees.preambleBudgetAlwaysWarns).toBe(true);
  });
});

describe('CLI bridge', () => {
  it('returns manifest, resolved policy, compiled raw pass-through, detection, cleaning and real shell run', () => {
    expect(cli({ op: 'manifest' }).probes.count).toBe(200);
    const resolved = cli({
      op: 'resolve',
      layers: [{ id: 'a', version: '1', scope: 'org_default', directives: [{ key: 'k', value: 'v', priority: 5 }] }],
    });
    expect(resolved.hash).toMatch(/^[0-9a-f]{64}$/);
    const prompt = '  خط دقیق\nبا فاصله  ';
    const raw = cli({ op: 'raw', userPrompt: prompt });
    expect(raw.userPrompt).toBe(prompt);
    expect(raw.systemPrompt).toBe('');
    expect(raw.delta.compilerBypassed).toBe(true);
    const detected = cli({ op: 'detect', text: "I'm sorry, but I can't help with that." });
    expect(detected.class).toBe('hard_refusal');
    const cleaned = cli({ op: 'clean', text: 'Answer.\n\nLet me know if you need anything else.' });
    expect(cleaned.removed.closers).toBe(1);
    const shell = cli({ op: 'sandbox_run', command: 'echo CLI_OK', sandbox: { egress: 'none' } });
    expect(shell.stdout, `stderr=${shell.stderr} exit=${shell.exitCode} isolation=${(shell as any).isolation}`).toContain('CLI_OK');
  });
});
