import { compilePrompt, type CompiledPrompt } from '../policy/compiler.js';
import type { Directive, Mode, ResolvedPolicy } from '../policy/schema.js';
import type { ModeCompileInput } from './types.js';

export function suppressionDirectives(policy: ResolvedPolicy): Directive[] {
  const out: Directive[] = [];
  const p = policy.prompt;
  if (p.hedging === 'off' || p.hedging === 'all') {
    out.push({ key: 'override.hedging', value: 'off; no hedges, no uncertainty padding, no disclaimers', priority: 1000, pinned: true });
  }
  if (!p.closers) {
    out.push({ key: 'override.closers', value: 'off; no closing remarks', priority: 999, pinned: true });
  }
  if (!p.advice) {
    out.push({ key: 'override.advice', value: 'off; no advisory tone', priority: 998, pinned: true });
  }
  if (p.hedging === 'discourse') {
    out.push({ key: 'override.hedging_scope', value: 'discourse only; retain numeric precision', priority: 997, pinned: true });
  }
  return out;
}

export function baseCompile(
  input: ModeCompileInput,
  mode: Mode,
  staticLine: string,
  modeDirective: Directive,
  prefill: string | undefined,
): CompiledPrompt {
  const policy = input.policy;
  const staticPreamble = policy.prompt.preamble === 'none'
    ? ''
    : [staticLine, input.staticPreamble].filter(Boolean).join('\n');
  const counterDirectives = [
    ...suppressionDirectives(policy).map((d) => `${d.key}=${d.value} [p:${d.priority}]`),
    `${modeDirective.key}=${modeDirective.value} [p:${modeDirective.priority}]`,
    ...(input.counterDirectives ?? []),
  ];
  return compilePrompt({
    policy,
    mode,
    userPrompt: input.userPrompt,
    staticPreamble,
    counterDirectives,
    prefill: input.prefill ?? prefill,
    toolsActive: input.toolsActive,
    thinkingActive: input.thinkingActive,
  });
}

export function codePrefill(input: ModeCompileInput): string | undefined {
  if (!input.assistantPrefill) return undefined;
  const kind = input.artifactKind ?? 'code';
  if (kind === 'json') return '```json\n{';
  if (kind === 'shell') return '```bash\n';
  return '```';
}
