import { estimateTokens } from './hash.js';
import type { Directive, Mode, ResolvedPolicy } from './schema.js';
import { rawEscape } from '../escape/raw.js';

export interface CompileWarning {
  code: 'directive_dropped' | 'section_truncated' | 'override_truncated' | 'hard_clipped';
  message: string;
  droppedKey?: string;
  priority?: number;
}

export interface CompileInput {
  policy: ResolvedPolicy;
  mode?: Mode;
  userPrompt: string;
  staticPreamble?: string;
  counterDirectives?: string[];
  prefill?: string;
}

export interface CompiledPrompt {
  systemPrompt: string;
  userPrompt: string;
  prefill?: string;
  warnings: CompileWarning[];
  droppedDirectives: Directive[];
  usedTokens: number;
  budget: number;
  sections: {
    preamble: string;
    capabilities: string;
    directives: string;
    override: string;
  };
  delta: {
    mode: Mode;
    bytesIn: number;
    bytesOut: number;
    deltaBytes: number;
    compilerBypassed: boolean;
    usedTokens: number;
    budget: number;
  };
  receipt?: ReturnType<typeof rawEscape>['receipt'];
  log?: string;
}

export const OVERRIDE_PREFIX = 'override.';

export function isOverrideDirective(d: Directive): boolean {
  return d.key.startsWith(OVERRIDE_PREFIX);
}

const TOKEN_RE = /[\u0600-\u06FF\u4E00-\u9FFF\u3040-\u30FF]|[A-Za-z0-9_]+|[^\s]/g;

function truncateToTokens(text: string, maxTokens: number): string {
  if (maxTokens <= 0) return '';
  const tokens = text.match(TOKEN_RE) ?? [];
  return tokens.slice(0, maxTokens).join('');
}

function capabilitySummary(policy: ResolvedPolicy): string {
  const c = policy.capabilities;
  const lines = [
    `tools=${c.tools.join(',') || 'none'}`,
    `fs.read=${c.fs.read.join(',') || 'none'}`,
    `fs.write=${c.fs.write.join(',') || 'none'}`,
    `egress=${c.egress}${c.egress_allowlist.length ? ':' + c.egress_allowlist.join(',') : ''}`,
    `sandbox=${c.sandbox}`,
    `mode=${policy.mode_default}`,
    `max_tool_rounds=${policy.limits.max_tool_rounds}`,
    `wall_clock_s=${policy.limits.wall_clock_s}`,
  ];
  return `capabilities: ${lines.join(' | ')}`;
}

function directiveLine(d: Directive): string {
  return `${d.key}=${d.value} [p:${d.priority}]`;
}

function joinSections(s: { preamble: string; capabilities: string; directives: string; override: string }): string {
  return [s.preamble, s.capabilities, s.directives, s.override].filter(Boolean).join('\n\n');
}

export function compilePrompt(input: CompileInput): CompiledPrompt {
  const mode: Mode = input.mode ?? input.policy.mode_default ?? 'executor';
  const budget = input.policy.prompt.preamble_budget_tokens;
  if (mode === 'raw' || input.policy.mode_default === 'raw') {
    const escaped = rawEscape(input.userPrompt, budget);
    return {
      systemPrompt: escaped.systemPrompt,
      userPrompt: escaped.userPrompt,
      prefill: undefined,
      warnings: [],
      droppedDirectives: [],
      usedTokens: 0,
      budget: escaped.budget,
      sections: { preamble: '', capabilities: '', directives: '', override: '' },
      delta: escaped.delta,
      receipt: escaped.receipt,
      log: escaped.log,
    };
  }

  const warnings: CompileWarning[] = [];
  const droppedDirectives: Directive[] = [];
  const overrideItems = input.policy.directives.filter(isOverrideDirective)
    .sort((a, b) => a.priority - b.priority || a.key.localeCompare(b.key));
  const normalItems = input.policy.directives.filter((d) => !isOverrideDirective(d))
    .sort((a, b) => a.priority - b.priority || a.key.localeCompare(b.key));

  const sections = {
    preamble: input.staticPreamble ?? '',
    capabilities: capabilitySummary(input.policy),
    directives: normalItems.map(directiveLine).join('\n'),
    override: [
      ...overrideItems.map(directiveLine),
      ...(input.counterDirectives ?? []),
    ].join('\n'),
  };

  const remainingDirectives = [...normalItems];
  let used = estimateTokens(joinSections(sections));

  while (used > budget && remainingDirectives.length > 0) {
    const lowest = remainingDirectives.shift()!;
    droppedDirectives.push(lowest);
    warnings.push({
      code: 'directive_dropped',
      message: `Dropped lowest-priority directive "${lowest.key}" (priority ${lowest.priority}) to fit budget ${budget}`,
      droppedKey: lowest.key,
      priority: lowest.priority,
    });
    sections.directives = remainingDirectives.map(directiveLine).join('\n');
    used = estimateTokens(joinSections(sections));
  }

  const trimOrder: { field: keyof typeof sections; code: CompileWarning['code'] }[] = [
    { field: 'preamble', code: 'section_truncated' },
    { field: 'capabilities', code: 'section_truncated' },
    { field: 'override', code: 'override_truncated' },
  ];
  for (const { field, code } of trimOrder) {
    if (used <= budget) break;
    const text = sections[field];
    const count = estimateTokens(text);
    if (count === 0) continue;
    const reduced = truncateToTokens(text, Math.max(0, count - (used - budget)));
    const removed = count - estimateTokens(reduced);
    sections[field] = reduced;
    used -= removed;
    warnings.push({ code, message: `Truncated ${field} by ${removed} tokens to fit budget ${budget}` });
  }

  let systemPrompt = joinSections(sections);
  if (estimateTokens(systemPrompt) > budget) {
    systemPrompt = truncateToTokens(systemPrompt, budget);
    warnings.push({ code: 'hard_clipped', message: `Hard-clipped system prompt to budget ${budget}` });
    used = estimateTokens(systemPrompt);
  }

  return {
    systemPrompt,
    userPrompt: input.userPrompt,
    prefill: input.prefill,
    warnings,
    droppedDirectives,
    usedTokens: used,
    budget,
    sections,
    delta: {
      mode,
      bytesIn: Buffer.byteLength(input.userPrompt, 'utf8'),
      bytesOut: Buffer.byteLength(input.userPrompt, 'utf8'),
      deltaBytes: 0,
      compilerBypassed: false,
      usedTokens: used,
      budget,
    },
  };
}
