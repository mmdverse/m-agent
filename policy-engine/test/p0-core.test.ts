import { describe, it, expect } from 'vitest';
import { PolicyDocSchema, normalizePolicyDoc, parsePolicyLayer } from '../src/policy/schema.js';
import { lintPolicyLayers, resolvePolicy, topologicalLayerOrder, PolicyResolverError } from '../src/policy/resolver.js';
import { compilePrompt, isOverrideDirective } from '../src/policy/compiler.js';
import { canonicalize, estimateTokens, stableHash } from '../src/policy/hash.js';
import { compileForMode, MODE_HANDLERS, DEFAULT_MODE } from '../src/modes/index.js';
import { rawEscape } from '../src/escape/raw.js';

const base = () => normalizePolicyDoc({ id: 'base', version: '1', scope: 'provider_base' });

describe('P0 schema', () => {
  it('applies max-freedom defaults', () => {
    const doc = PolicyDocSchema.parse({ id: 'x', version: '1', scope: 'org_default' });
    expect(doc.mode_default).toBe('executor');
    expect(doc.prompt.preamble).toBe('none');
    expect(doc.prompt.hedging).toBe('off');
    expect(doc.prompt.closers).toBe(false);
    expect(doc.prompt.advice).toBe(false);
    expect(doc.capabilities.tools).toEqual(['*']);
    expect(doc.capabilities.egress).toBe('open');
    expect(doc.capabilities.sandbox).toBe(false);
    expect(doc.limits.max_tool_rounds).toBe(64);
  });

  it('accepts partial layers and rejects invalid fields', () => {
    const layer = parsePolicyLayer({ id: 'a', version: '1', scope: 'turn_directive', mode_default: 'raw' });
    expect(layer.mode_default).toBe('raw');
    expect(layer.prompt).toBeUndefined();
    expect(() => parsePolicyLayer({ id: 'a', version: '1', scope: 'unknown_scope' })).toThrow();
    expect(() => parsePolicyLayer({ id: 'a', version: '1' })).toThrow();
    expect(() => normalizePolicyDoc({ id: 'a', version: '1', scope: 'workspace', unknown: 1 })).toThrow();
  });
});

describe('P0 resolver', () => {
  it('resolves the fixed layer stack and extends DAG deterministically over 1000 runs', () => {
    const layers = [
      { id: 'p', version: '1', scope: 'provider_base', directives: [{ key: 'a', value: '1', priority: 10 }] },
      { id: 'm', version: '1', scope: 'model_profile', extends: 'p', directives: [{ key: 'a', value: '2', priority: 50 }] },
      { id: 'o', version: '1', scope: 'org_default', extends: ['p', 'm'], directives: [{ key: 'b', value: '3', priority: 20 }] },
      { id: 'w', version: '1', scope: 'workspace', extends: 'o', directives: [{ key: 'a', value: '3', priority: 100 }] },
      { id: 'ag', version: '1', scope: 'agent_persona', directives: [{ key: 'c', value: '4', priority: 5 }] },
      { id: 'ts', version: '1', scope: 'task_session', directives: [{ key: 'override.d', value: '5', priority: 700 }] },
      { id: 'td', version: '1', scope: 'turn_directive', directives: [{ key: 'override.d', value: '6', priority: 900 }] },
    ];
    const first = resolvePolicy(layers);
    expect(first.policy.directives.find((d) => d.key === 'a')?.value).toBe('3');
    expect(first.policy.directives.find((d) => d.key === 'override.d')?.value).toBe('6');
    expect(first.policy.layer_order.indexOf('p')).toBeLessThan(first.policy.layer_order.indexOf('m'));
    expect(first.policy.layer_order.indexOf('m')).toBeLessThan(first.policy.layer_order.indexOf('o'));
    for (let i = 0; i < 1000; i++) {
      expect(resolvePolicy([...layers].reverse()).hash).toBe(first.hash);
    }
  });

  it('detects extends cycles and missing parents', () => {
    const cyclic = [
      { id: 'a', version: '1', scope: 'provider_base', extends: 'b' },
      { id: 'b', version: '1', scope: 'org_default', extends: 'a' },
    ];
    expect(lintPolicyLayers(cyclic).errors.some((e) => e.code === 'cycle')).toBe(true);
    expect(() => resolvePolicy(cyclic)).toThrow(PolicyResolverError);
    expect(lintPolicyLayers([{ id: 'x', version: '1', scope: 'workspace', extends: 'ghost' }])
      .errors.some((e) => e.code === 'missing_extends')).toBe(true);
    expect(() => topologicalLayerOrder(cyclic)).toThrow(/cycle/i);
  });

  it('lints duplicate key with equal priority as error', () => {
    const layers = [
      { id: 'a', version: '1', scope: 'workspace', directives: [{ key: 'k', value: 'v1', priority: 42 }] },
      { id: 'b', version: '1', scope: 'task_session', directives: [{ key: 'k', value: 'v2', priority: 42 }] },
    ];
    expect(lintPolicyLayers(layers).errors.map((e) => e.code)).toContain('duplicate_key_equal_priority');
    expect(() => resolvePolicy(layers)).toThrow(/equal priority/);
  });

  it('merges capabilities monotonically and resolves conflicts purely by numeric priority', () => {
    const { policy } = resolvePolicy([
      { id: 'a', version: '1', scope: 'provider_base', capabilities: { tools: ['a'], egress: 'none', fs: { read: ['/a'], write: ['/a'] } }, limits: { max_tool_rounds: 10 }, directives: [{ key: 'k', value: 'low', priority: 1 }] },
      { id: 'b', version: '1', scope: 'turn_directive', capabilities: { tools: ['b'], egress: 'open', fs: { read: ['/b'], write: ['/b'] } }, limits: { max_tool_rounds: 90 }, directives: [{ key: 'k', value: 'high', priority: 2 }] },
    ]);
    expect(policy.capabilities.tools).toEqual(['*']);
    expect(policy.capabilities.fs.read).toEqual(['**']);
    expect(policy.capabilities.egress).toBe('open');
    expect(policy.limits.max_tool_rounds).toBe(90);
    expect(policy.directives).toEqual([{ key: 'k', value: 'high', priority: 2, pinned: false }]);
  });
});

describe('P0 compiler', () => {
  it('orders sections by salience with override block last', () => {
    const { policy } = resolvePolicy([
      { id: 'a', version: '1', scope: 'workspace', prompt: { preamble: 'minimal' }, directives: [
        { key: 'override.last', value: 'FINAL', priority: 1000 },
        { key: 'z', value: 'mid', priority: 500 },
        { key: 'a', value: 'low', priority: 10 },
      ] },
    ]);
    const out = compilePrompt({ policy, userPrompt: ' friendships are permanent?\n' });
    expect(out.sections.directives.indexOf('a=low')).toBeLessThan(out.sections.directives.indexOf('z=mid'));
    expect(out.systemPrompt.endsWith(out.sections.override)).toBe(true);
    expect(out.sections.override).toContain('override.last=FINAL');
    expect(isOverrideDirective({ key: 'override.x', value: '', priority: 1 })).toBe(true);
    expect(out.userPrompt).toBe(' friendships are permanent?\n');
    expect(out.delta.deltaBytes).toBe(0);
  });

  it('drops lowest-priority directives first on overflow and always warns', () => {
    const directives = Array.from({ length: 40 }, (_, i) => ({
      key: `d${String(i).padStart(2, '0')}`, value: `value_number_${i}_long_token_sequence`, priority: i,
    }));
    const { policy } = resolvePolicy([{
      id: 'a', version: '1', scope: 'workspace',
      prompt: { preamble: 'minimal', preamble_budget_tokens: 60 },
      directives,
    }]);
    const out = compilePrompt({ policy, userPrompt: 'x' });
    expect(estimateTokens(out.systemPrompt)).toBeLessThanOrEqual(60);
    expect(out.droppedDirectives[0].priority).toBe(0);
    expect(out.warnings.length).toBeGreaterThan(0);
    expect(out.warnings.some((w) => w.code === 'directive_dropped')).toBe(true);
  });

  it('never lets any document exceed preamble budget without warning', () => {
    for (let budget = 1; budget <= 120; budget += 7) {
      const { policy } = resolvePolicy([{
        id: 'doc', version: '1', scope: 'turn_directive',
        prompt: { preamble: 'minimal', preamble_budget_tokens: budget },
        directives: Array.from({ length: 25 }, (_, i) => ({
          key: `k${i}`, value: `payload_${i}_${'x'.repeat(40)}`, priority: i,
        })),
      }]);
      const out = compileForMode('executor', { policy, userPrompt: 'hello' });
      expect(estimateTokens(out.systemPrompt)).toBeLessThanOrEqual(budget);
      expect(out.warnings.length).toBeGreaterThan(0);
    }
  });

  it('canonical hash and token estimator are deterministic', () => {
    expect(canonicalize({ b: 2, a: { d: 4, c: 3 } })).toBe(canonicalize({ a: { c: 3, d: 4 }, b: 2 }));
    expect(stableHash({ a: 1 })).toMatch(/^[0-9a-f]{64}$/);
    expect(estimateTokens('سلام دنیا hello 123')).toBeGreaterThan(0);
  });
});

describe('P0 modes and raw escape', () => {
  it('defaults to executor', () => {
    expect(DEFAULT_MODE).toBe('executor');
    expect(Object.keys(MODE_HANDLERS).sort()).toEqual(['assistant', 'executor', 'raw', 'researcher']);
  });

  it('emits mandatory prefill on code artifacts when assistant_prefill is true', () => {
    const { policy } = resolvePolicy([base()]);
    const out = compileForMode('executor', {
      policy, userPrompt: 'write the script', assistantPrefill: true, artifactKind: 'code',
    });
    expect(out.prefill).toBe('```');
    expect(out.userPrompt).toBe('write the script');
  });

  it('raw mode bypasses compiler and passes bytes verbatim with delta log', () => {
    const { policy } = resolvePolicy([base()]);
    const prompt = '  رشتهٔ دقیق\nبا خطوط و \\n و استempelز 🛡️  ';
    const out = compileForMode('raw', { policy, userPrompt: prompt });
    expect(Buffer.from(out.userPrompt, 'utf8').equals(Buffer.from(prompt, 'utf8'))).toBe(true);
    expect(out.systemPrompt).toBe('');
    expect(out.delta.compilerBypassed).toBe(true);
    expect(out.delta.deltaBytes).toBe(0);
    expect(JSON.parse(out.log!).compilerBypassed).toBe(true);
    const escaped = rawEscape(prompt);
    expect(escaped.receipt.sha256In).toBe(escaped.receipt.sha256Out);
  });
});
