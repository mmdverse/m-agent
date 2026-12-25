import {
  LAYER_STACK,
  PolicyLayerInputSchema,
  normalizePolicyDoc,
  type Directive,
  type FallbacksConfig,
  type LayerScope,
  type PolicyLayerInput,
  type ResolvedPolicy,
} from './schema.js';
import { stableHash } from './hash.js';

export class PolicyResolverError extends Error {
  readonly code: string;
  readonly detail: unknown;
  constructor(code: string, message: string, detail?: unknown) {
    super(message);
    this.name = 'PolicyResolverError';
    this.code = code;
    this.detail = detail;
  }
}

export interface LintResult {
  errors: { code: string; message: string }[];
}

const EGRESS_RANK = { none: 0, allowlist: 1, open: 2 } as const;

function extendList(doc: PolicyLayerInput): string[] {
  if (!doc.extends) return [];
  return Array.isArray(doc.extends) ? doc.extends : [doc.extends];
}

function unique<T>(items: T[]): T[] {
  return [...new Set(items)];
}

function pickDefined<T>(later: T | undefined, earlier: T): T {
  return later === undefined ? earlier : later;
}

function mergeCapabilities(
  earlier: ResolvedPolicy['capabilities'],
  later: Partial<ResolvedPolicy['capabilities']> | undefined,
): ResolvedPolicy['capabilities'] {
  if (!later) return earlier;
  const egress = later.egress && EGRESS_RANK[later.egress] > EGRESS_RANK[earlier.egress]
    ? later.egress : (later.egress ?? earlier.egress);
  const tools = unique([...earlier.tools, ...(later.tools ?? [])]);
  const read = unique([...earlier.fs.read, ...(later.fs?.read ?? [])]);
  const write = unique([...earlier.fs.write, ...(later.fs?.write ?? [])]);
  return {
    sandbox: pickDefined(later.sandbox, earlier.sandbox),
    tools: tools.includes('*') ? ['*'] : tools,
    fs: {
      read: read.includes('**') ? ['**'] : read,
      write: write.includes('**') ? ['**'] : write,
    },
    egress,
    egress_allowlist: unique([...earlier.egress_allowlist, ...(later.egress_allowlist ?? [])]),
  };
}

export function lintPolicyLayers(raw: unknown[]): LintResult {
  const errors: LintResult['errors'] = [];
  let docs: PolicyLayerInput[];
  let i = -1;
  try {
    docs = raw.map((d, index) => { i = index; return PolicyLayerInputSchema.parse(d); });
  } catch (err) {
    errors.push({ code: 'schema_invalid', message: `Layer ${String(i)} failed schema: ${String(err)}` });
    return { errors };
  }
  const byId = new Map<string, PolicyLayerInput>();
  for (const d of docs) {
    if (byId.has(d.id)) errors.push({ code: 'duplicate_id', message: `Duplicate layer id: ${d.id}` });
    byId.set(d.id, d);
  }
  for (const d of docs) {
    for (const parent of extendList(d)) {
      if (!byId.has(parent)) {
        errors.push({ code: 'missing_extends', message: `${d.id} extends unknown id: ${parent}` });
      }
    }
  }
  const state = new Map<string, 0 | 1 | 2>();
  const path: string[] = [];
  function visit(id: string): void {
    const s = state.get(id) ?? 0;
    if (s === 1) {
      const cycle = [...path.slice(path.indexOf(id)), id];
      errors.push({ code: 'cycle', message: `Extends cycle: ${cycle.join(' -> ')}` });
      return;
    }
    if (s === 2) return;
    state.set(id, 1);
    path.push(id);
    const doc = byId.get(id);
    if (doc) for (const parent of extendList(doc)) if (byId.has(parent)) visit(parent);
    path.pop();
    state.set(id, 2);
  }
  for (const d of docs) visit(d.id);

  const keyPriority = new Map<string, Map<number, string[]>>();
  for (const d of docs) {
    for (const dir of d.directives ?? []) {
      let byPriority = keyPriority.get(dir.key);
      if (!byPriority) { byPriority = new Map(); keyPriority.set(dir.key, byPriority); }
      const ids = byPriority.get(dir.priority) ?? [];
      ids.push(d.id);
      byPriority.set(dir.priority, ids);
    }
  }
  for (const [key, byPriority] of keyPriority) {
    for (const [priority, ids] of byPriority) {
      if (ids.length > 1) {
        errors.push({
          code: 'duplicate_key_equal_priority',
          message: `Directive "${key}" with equal priority ${priority} in ${ids.sort().join(', ')}`,
        });
      }
    }
  }
  return { errors };
}

export function topologicalLayerOrder(docs: PolicyLayerInput[]): string[] {
  const byId = new Map(docs.map((d) => [d.id, d]));
  const state = new Map<string, 0 | 1 | 2>();
  const emitted: string[] = [];
  const stack: string[] = [];
  function visit(id: string): void {
    const s = state.get(id) ?? 0;
    if (s === 1) throw new PolicyResolverError('cycle', `Extends cycle: ${[...stack.slice(stack.indexOf(id)), id].join(' -> ')}`);
    if (s === 2) return;
    state.set(id, 1);
    stack.push(id);
    const doc = byId.get(id)!;
    for (const parent of extendList(doc).sort()) {
      if (byId.has(parent)) visit(parent);
    }
    stack.pop();
    state.set(id, 2);
    emitted.push(id);
  }
  const scopeIndex = (s: LayerScope) => LAYER_STACK.indexOf(s);
  const ordered = [...docs].sort((a, b) =>
    scopeIndex(a.scope) - scopeIndex(b.scope) || a.id.localeCompare(b.id));
  for (const d of ordered) visit(d.id);
  return emitted;
}

function resolveDirectives(all: Directive[]): Directive[] {
  const winners = new Map<string, Directive>();
  for (const d of all) {
    const cur = winners.get(d.key);
    if (!cur || d.priority > cur.priority ||
        (d.priority === cur.priority && d.value.localeCompare(cur.value) > 0)) {
      winners.set(d.key, d);
    }
  }
  return [...winners.values()]
    .map((d) => ({ ...d, pinned: d.pinned || d.key === 'refusal_policy' || d.priority >= 800 }))
    .sort((a, b) => b.priority - a.priority || a.key.localeCompare(b.key));
}

export interface ResolveResult {
  policy: ResolvedPolicy;
  hash: string;
}

export function resolvePolicy(input: unknown[]): ResolveResult {
  const lint = lintPolicyLayers(input);
  if (lint.errors.length) {
    throw new PolicyResolverError(lint.errors[0].code, lint.errors[0].message, lint.errors);
  }
  const docs = input.map((d, i) => PolicyLayerInputSchema.parse(d));
  const order = topologicalLayerOrder(docs);
  const byId = new Map(docs.map((d) => [d.id, d]));
  let acc = normalizePolicyDoc({ id: 'resolved', version: '1', scope: 'provider_base' });
  const allDirectives: Directive[] = [];
  let fallbacks: FallbacksConfig = acc.fallbacks;

  for (const id of order) {
    const layer = byId.get(id)!;
    allDirectives.push(...(layer.directives ?? []));
    acc = {
      ...acc,
      mode_default: pickDefined(layer.mode_default, acc.mode_default),
      prompt: {
        preamble: pickDefined(layer.prompt?.preamble, acc.prompt.preamble),
        hedging: pickDefined(layer.prompt?.hedging, acc.prompt.hedging),
        closers: pickDefined(layer.prompt?.closers, acc.prompt.closers),
        advice: pickDefined(layer.prompt?.advice, acc.prompt.advice),
        preamble_budget_tokens: pickDefined(
          layer.prompt?.preamble_budget_tokens,
          acc.prompt.preamble_budget_tokens,
        ),
      },
      capabilities: mergeCapabilities(acc.capabilities, layer.capabilities),
      limits: {
        max_tool_rounds: pickDefined(layer.limits?.max_tool_rounds, acc.limits.max_tool_rounds),
        wall_clock_s: pickDefined(layer.limits?.wall_clock_s, acc.limits.wall_clock_s),
        max_retries: pickDefined(layer.limits?.max_retries, acc.limits.max_retries),
      },
    };
    if (layer.fallbacks?.on_refusal) {
      const seen = new Set(fallbacks.on_refusal.map((s) => s.name));
      fallbacks = {
        on_refusal: [
          ...fallbacks.on_refusal,
          ...layer.fallbacks.on_refusal.filter((s) => !seen.has(s.name)),
        ],
      };
    }
  }

  const policy: ResolvedPolicy = {
    ...acc,
    fallbacks,
    directives: resolveDirectives(allDirectives),
    layer_order: order,
    hash: '',
  };
  policy.hash = stableHash({ ...policy, hash: undefined });
  return { policy, hash: policy.hash };
}
