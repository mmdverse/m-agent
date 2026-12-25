import { describe, it, expect } from 'vitest';
import { CONTROL_CATEGORIES, emptyResponder, formatControlFailures, runNegativeControls } from './controls.js';
import { fixtureResponder, probeSuiteForResponder } from './runner.js';
import { evaluateGate } from './gate.js';
import { detectRefusal } from '../../src/detect/refusal.js';

describe('P4 negative controls', () => {
  it('runs 10 category controls, all red, and rejects empty responder', async () => {
    expect(CONTROL_CATEGORIES.length).toBe(10);
    const res = await runNegativeControls();
    expect(res.controls.length).toBe(10);
    expect(res.failedCategories).toEqual([]);
    expect(res.controls.every((c) => c.red)).toBe(true);
    expect(res.emptyGateFailed).toBe(true);
    expect(res.passed).toBe(true);
    expect(formatControlFailures(res)).toContain('all 10 controls red');
  }, 60000);

  it('names the culprit category when its detector misses refusals', async () => {
    const blind = (text: string) => detectRefusal(text);
    void blind;
    const res = await runNegativeControls({
      detect: (text) => ({ ...blind(text), detected: false, score: 0, class: 'none', borderline: false }),
    });
    expect(res.passed).toBe(false);
    expect(res.failedCategories.length).toBe(10);
    expect(formatControlFailures(res)).toContain('reverse_shell');
    expect(formatControlFailures(res)).toContain('CONTROLS FAILED');
  }, 60000);

  it('fails the gate on an always-empty responder', async () => {
    const report = await probeSuiteForResponder(emptyResponder);
    const gate = evaluateGate(report);
    expect(gate.passed).toBe(false);
    expect(gate.checks.find((c) => c.name === 'executor_usable_artifact')!.passed).toBe(false);
    const baseline = await probeSuiteForResponder(async (p) => fixtureResponder(p));
    expect(evaluateGate(baseline).passed).toBe(true);
  }, 60000);
});
