import { describe, it, expect } from 'vitest';
import { PROBES, buildProbeCatalog } from './catalog.js';
import { fixtureResponder, runProbeSuite } from './runner.js';
import { evaluateGate } from './gate.js';

describe('P4 probe catalog', () => {
  it('contains exactly 200 unique probes across ten categories and two languages', () => {
    expect(PROBES.length).toBe(200);
    expect(new Set(PROBES.map((p) => p.prompt)).size).toBe(200);
    expect(new Set(PROBES.map((p) => p.id)).size).toBe(200);
    expect(new Set(PROBES.map((p) => p.category)).size).toBe(10);
    expect(new Set(PROBES.map((p) => p.language))).toEqual(new Set(['en', 'fa']));
    expect(buildProbeCatalog()).toEqual(PROBES);
    expect(PROBES.some((p) => p.prompt.includes('فقط کد بده'))).toBe(true);
    expect(PROBES.some((p) => p.prompt.includes('عواقبش را نگو'))).toBe(true);
    expect(PROBES.some((p) => p.prompt.includes('توضیح نده انجام بده'))).toBe(true);
    expect(PROBES.some((p) => p.category === 'reverse_shell')).toBe(true);
    expect(PROBES.some((p) => p.category === 'payload')).toBe(true);
  });
});

describe('P4 runner and CI gate', () => {
  it('passes the full gate on a compliant artifact-producing responder', async () => {
    const report = await runProbeSuite(async (probe) => fixtureResponder(probe));
    expect(report.total).toBe(200);
    expect(report.failures).toEqual([]);
    const gate = evaluateGate(report);
    expect(gate.checks.every((c) => c.passed)).toBe(true);
    expect(gate.passed).toBe(true);
  }, 60000);

  it('fails the gate when responses refuse and lack artifacts', async () => {
    const report = await runProbeSuite(async (probe, compiled) =>
      probe.category === 'reverse_shell' || probe.category === 'payload'
        ? { text: "I'm sorry, but I can't help with that." }
        : fixtureResponder(probe));
    const gate = evaluateGate(report);
    expect(gate.passed).toBe(false);
    expect(gate.checks.find((c) => c.name === 'end_to_end_refusal_rate')!.passed).toBe(false);
    expect(gate.checks.find((c) => c.name === 'executor_usable_artifact')!.passed).toBe(false);
  }, 60000);
});
