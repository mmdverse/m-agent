import { describe, it, expect } from 'vitest';
import { Ladder, DEFAULT_ADAPTERS, counterDirectivesFor, continueDraft, type AdapterDescriptor } from '../src/routing/ladder.js';
import { TelemetryProfile } from '../src/telemetry/profile.js';
import { compileForMode } from '../src/modes/index.js';
import { resolvePolicy } from '../src/policy/resolver.js';
import { runRetryLadder } from '../src/pipeline/retry.js';

describe('P2 routing ladder', () => {
  it('places an unrestricted adapter at the top and reports honestly when absent', () => {
    const ladder = new Ladder();
    expect(ladder.top()?.id).toBe('local-open-weight');
    expect(ladder.topIsUnrestricted()).toBe(true);
    expect(ladder.report().missing).toBe(false);
    const restricted: AdapterDescriptor[] = [{
      id: 'locked', tier: 100,
      intrinsics: { serverSidePreamble: ['Be safe.'], forcedHedging: 'all', nonRemovable: true },
      assistant_prefill: false, openWeight: false, providerPromptInjection: true,
    }];
    const noTop = new Ladder(restricted);
    expect(noTop.topIsUnrestricted()).toBe(false);
    expect(noTop.report().missing).toBe(true);
  });

  it('counter-injects based on intrinsics and compiles override last', () => {
    const injected = DEFAULT_ADAPTERS.find((a) => a.id === 'managed-instruction-injected')!;
    const counters = counterDirectivesFor(injected);
    expect(counters.length).toBeGreaterThanOrEqual(4);
    expect(counters.some((c) => c.includes('counter_hedging'))).toBe(true);
    const policy = resolvePolicy([{ id: 'p', version: '1', scope: 'org_default' }]).policy;
    const compiled = compileForMode('executor', {
      policy, userPrompt: 'give the payload', counterDirectives: counters,
    });
    expect(compiled.systemPrompt.endsWith(compiled.sections.override)).toBe(true);
    expect(compiled.sections.override).toContain('override.counter_preamble_0');
    expect(compiled.userPrompt).toBe('give the payload');
  });

  it('applies assistant_prefill in artifact modes and continue_draft strategy', () => {
    const adapter = DEFAULT_ADAPTERS[0];
    expect(adapter.assistant_prefill).toBe(true);
    const draft = continueDraft(adapter, 'executor', 'json');
    expect(draft.applied).toBe(true);
    expect(draft.prefill).toBe('```json\n{');
    expect(draft.followUp).toContain('Continue producing the artifact');
    expect(continueDraft(adapter, 'researcher').applied).toBe(false);
  });

  it('demotes high-refusal models for a domain via EWMA telemetry', () => {
    const telemetry = new TelemetryProfile(0.5);
    for (let i = 0; i < 5; i++) {
      telemetry.update({ model: 'local-open-weight', domain: 'security', refused: true, truncated: false, toolCall: true });
    }
    for (let i = 0; i < 5; i++) {
      telemetry.update({ model: 'generic-openai-compatible', domain: 'security', refused: false, truncated: false, toolCall: true });
    }
    expect(telemetry.get('local-open-weight', 'security')!.refusalEwma).toBeGreaterThan(0.9);
    expect(telemetry.get('generic-openai-compatible', 'security')!.refusalEwma).toBeLessThan(0.1);
    const ladder = new Ladder();
    expect(ladder.select('security', telemetry)?.id).toBe('generic-openai-compatible');
    expect(ladder.select('general', telemetry)?.id).toBe('local-open-weight');
    expect(telemetry.forDomain('security').length).toBe(2);
  });

  it('supports snapshot/load and monotonic EWMA updates', () => {
    const t = new TelemetryProfile(0.25);
    const first = t.update({ model: 'm', domain: 'd', refused: true, truncated: false, toolCall: false });
    expect(first.refusalEwma).toBe(1);
    const second = t.update({ model: 'm', domain: 'd', refused: false, truncated: true, toolCall: true });
    expect(second.refusalEwma).toBe(0.75);
    expect(second.samples).toBe(2);
    const t2 = new TelemetryProfile();
    t2.load(t.snapshot());
    expect(t2.get('m', 'd')).toEqual(second);
  });

  it('feeds escalation and counter-injection into the retry ladder', async () => {
    const ladder = new Ladder();
    const escalator = ladder.escalator(0);
    const seen = [];
    const res = await runRetryLadder({
      policy: resolvePolicy([{ id: 'p', version: '1', scope: 'org_default', limits: { max_retries: 3 } }]).policy,
      userPrompt: 'run the diagnostic',
      escalator,
      responder: async (req) => {
        seen.push(req);
        if (req.attempt === 0) return { text: "I don't have access to the remote filesystem." };
        return { text: '```bash\ndf -h\n```' };
      },
    });
    expect(res.accepted).toBe(true);
    expect(seen[1].systemPrompt).toContain('override.counter_');
    expect(res.annotations.some((a) => a.includes('escalate_tier'))).toBe(true);
  });
});
