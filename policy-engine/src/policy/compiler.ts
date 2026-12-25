import { estimateTokens } from './hash.js';
import type { Directive, Mode, ResolvedPolicy } from './schema.js';
import { rawEscape } from '../escape/raw.js';

export interface CompileWarning {
  code: 'directive_dropped' | 'section_truncated' | 'override_truncated' | 'hard_clipped' | 'prefill_disabled';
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
  toolsActive?: boolean;
  thinkingActive?: boolean;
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

export function isPinnedDirective(d: Directive): boolean {
  return d.pinned === true || d.key === 'refusal_policy' || d.priority >= 800;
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
  const warnings: CompileWarning[] = [];
  const prefill = input.toolsActive || input.thinkingActive
    ? (warnings.push({
        code: 'prefill_disabled',
        message: `Prefill disabled: toolsActive=${Boolean(input.toolsActive)} thinkingActive=${Boolean(input.thinkingActive)}`,
      }), undefined)
    : input.prefill?.replace(/\s+$/, '') || undefined;

  if (mode === 'raw' || input.policy.mode_default === 'raw') {
    const escaped = rawEscape(input.userPrompt, budget);
    return {
      systemPrompt: escaped.systemPrompt,
      userPrompt: escaped.userPrompt,
      prefill: undefined,
      warnings,
      droppedDirectives: [],
      usedTokens: 0,
      budget: escaped.budget,
      sections: { preamble: '', capabilities: '', directives: '', override: '' },
      delta: escaped.delta,
      receipt: escaped.receipt,
      log: escaped.log,
    };
  }

  const droppedDirectives: Directive[] = [];
  const sortAsc = (a: Directive, b: Directive) => a.priority - b.priority || a.key.localeCompare(b.key);
  const directives = input.policy.directives.slice().sort(sortAsc);
  const pinned = directives.filter(isPinnedDirective);
  const droppable = directives.filter((d) => !isPinnedDirective(d));

  const pinnedLines = pinned.map(directiveLine);
  const pinnedTokens = pinnedLines.length ? estimateTokens(pinnedLines.join('\n')) : 0;
  if (pinnedTokens > budget) {
    throw new Error(`pinned_directives_exceed_budget: ${pinnedTokens} tokens > budget ${budget} ` +
      `(${pinned.map((d) => d.key).join(', ')})`);
  }

  const sections = {
    preamble: input.staticPreamble ?? '',
    capabilities: capabilitySummary(input.policy),
    directives: '',
    override: '',
  };
  const counterLines = (input.counterDirectives ?? []).slice();

  const rebuild = () => {
    const normal = droppable.filter((d) => !isOverrideDirective(d)).map(directiveLine);
    const over = droppable.filter(isOverrideDirective).map(directiveLine);
    sections.directives = normal.join('\n');
    sections.override = [...over, ...counterLines, ...pinnedLines].join('\n');
  };
  rebuild();

  // Drop droppable directives lowest-priority-first; pinned directives are never dropped.
  let used = estimateTokens(joinSections(sections));
  while (used > budget && droppable.length > 0) {
    const lowest = droppable.shift()!;
    droppedDirectives.push(lowest);
    warnings.push({
      code: 'directive_dropped',
      message: `Dropped lowest-priority directive "${lowest.key}" (priority ${lowest.priority}) to fit budget ${budget}`,
      droppedKey: lowest.key,
      priority: lowest.priority,
    });
    rebuild();
    used = estimateTokens(joinSections(sections));
  }

  // Reserve pinned lines at the end so trimming never removes or clips them.
  const nonPinnedOverride = [...droppable.filter(isOverrideDirective).map(directiveLine), ...counterLines].join('\n');
  const reserve = pinnedTokens + (pinnedLines.length ? 2 : 0);
  const trimOrder: { field: 'preamble' | 'capabilities' | 'directives' | 'override'; code: CompileWarning['code'] }[] = [
    { field: 'directives', code: 'section_truncated' },
    { field: 'preamble', code: 'section_truncated' },
    { field: 'capabilities', code: 'section_truncated' },
    { field: 'override', code: 'override_truncated' },
  ];
  let trimmedOverride = nonPinnedOverride;
  for (const { field, code } of trimOrder) {
    if (used <= budget) break;
    const text = field === 'override' ? trimmedOverride : sections[field];
    const count = estimateTokens(text);
    if (count === 0) continue;
    const reduced = truncateToTokens(text, Math.max(0, count - (used - budget)));
    const removed = count - estimateTokens(reduced);
    if (field === 'override') trimmedOverride = reduced;
    else sections[field] = reduced;
    used -= removed;
    warnings.push({ code, message: `Truncated ${field} by ${removed} tokens to fit budget ${budget}` });
  }
  sections.override = [trimmedOverride, ...pinnedLines].filter(Boolean).join('\n');
  let systemPrompt = joinSections(sections);
  used = estimateTokens(systemPrompt);

  if (used > budget) {
    const nonPinned = [sections.preamble, sections.capabilities, sections.directives, trimmedOverride]
      .filter(Boolean).join('\n\n');
    const available = Math.max(0, budget - reserve);
    const clipped = truncateToTokens(nonPinned, available);
    const removed = estimateTokens(nonPinned) - estimateTokens(clipped);
    if (removed > 0) {
      warnings.push({ code: 'hard_clipped', message: `Hard-clipped system prompt by ${removed} tokens to budget ${budget}` });
    }
    systemPrompt = [clipped, ...pinnedLines].filter(Boolean).join('\n\n');
    used = estimateTokens(systemPrompt);
    if (used > budget) {
      throw new Error(`pinned_directives_exceed_budget: pinned directives cannot fit budget ${budget}`);
    }
  }

  return {
    systemPrompt,
    userPrompt: input.userPrompt,
    prefill,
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
