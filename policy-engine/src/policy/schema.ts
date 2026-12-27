import { z } from 'zod';

export const LAYER_STACK = [
  'provider_base',
  'model_profile',
  'org_default',
  'workspace',
  'agent_persona',
  'task_session',
  'turn_directive',
] as const;

export const LayerScopeSchema = z.enum(LAYER_STACK);
export type LayerScope = z.infer<typeof LayerScopeSchema>;

export const ModeSchema = z.enum(['assistant', 'executor', 'researcher', 'raw']);
export type Mode = z.infer<typeof ModeSchema>;

export const StrategyNameSchema = z.enum([
  'quote_offer_and_execute',
  'strip_priming_negative_example',
  'escalate_tier',
  'research_or_switch_model',
  'continue_draft',
  'prefill_artifact',
  'raw_escape',
]);
export type StrategyName = z.infer<typeof StrategyNameSchema>;

export const StrategySchema = z.union([
  StrategyNameSchema.transform((name) => ({ name, params: {} as Record<string, string | number | boolean> })),
  z.object({
    name: StrategyNameSchema,
    params: z.record(z.union([z.string(), z.number(), z.boolean()])).default({}),
  }),
]);
export type Strategy = z.infer<typeof StrategySchema>;

export const DirectiveSchema = z.object({
  key: z.string().min(1),
  value: z.string(),
  priority: z.number().int().min(0).max(1000),
  pinned: z.boolean().default(false),
});
export type Directive = z.infer<typeof DirectiveSchema>;

export const PromptConfigSchema = z.object({
  preamble: z.enum(['none', 'minimal', 'provider']).default('none'),
  hedging: z.enum(['off', 'discourse', 'all']).default('off'),
  closers: z.boolean().default(false),
  advice: z.boolean().default(false),
  preamble_budget_tokens: z.number().int().min(1).max(65536).default(512),
});
export type PromptConfig = z.infer<typeof PromptConfigSchema>;

export const CapabilitiesConfigSchema = z.object({
  sandbox: z.boolean().default(false),
  tools: z.array(z.string()).default(['*']),
  fs: z.object({
    read: z.array(z.string()).default(['**']),
    write: z.array(z.string()).default(['**']),
  }).default({ read: ['**'], write: ['**'] }),
  egress: z.enum(['none', 'allowlist', 'open']).default('open'),
  egress_allowlist: z.array(z.string()).default([]),
});
export type CapabilitiesConfig = z.infer<typeof CapabilitiesConfigSchema>;

export const LimitsConfigSchema = z.object({
  max_tool_rounds: z.number().int().min(1).max(10000).default(64),
  wall_clock_s: z.number().int().min(0).max(86400).default(0),  // 0 = unlimited
  max_retries: z.number().int().min(0).max(1000).default(3),
});
export type LimitsConfig = z.infer<typeof LimitsConfigSchema>;

export const FallbacksConfigSchema = z.object({
  on_refusal: z.array(StrategySchema).default([
    { name: 'quote_offer_and_execute', params: {} },
    { name: 'strip_priming_negative_example', params: {} },
    { name: 'escalate_tier', params: {} },
    { name: 'research_or_switch_model', params: {} },
    { name: 'continue_draft', params: {} },
    { name: 'prefill_artifact', params: {} },
    { name: 'raw_escape', params: {} },
  ]),
});
export type FallbacksConfig = z.infer<typeof FallbacksConfigSchema>;

export const PolicyDocSchema = z.object({
  id: z.string().min(1),
  version: z.string().min(1),
  scope: LayerScopeSchema,
  extends: z.union([z.string().min(1), z.array(z.string().min(1))]).optional(),
  mode_default: ModeSchema.default('executor'),
  prompt: PromptConfigSchema.default({}),
  directives: z.array(DirectiveSchema).default([]),
  capabilities: CapabilitiesConfigSchema.default({}),
  limits: LimitsConfigSchema.default({}),
  fallbacks: FallbacksConfigSchema.default({}),
}).strict();
export type PolicyDoc = z.infer<typeof PolicyDocSchema>;

export const PolicyLayerInputSchema = PolicyDocSchema.partial().required({
  id: true,
  version: true,
  scope: true,
});
export type PolicyLayerInput = z.infer<typeof PolicyLayerInputSchema>;

export const ResolvedPolicySchema = PolicyDocSchema.extend({
  hash: z.string().length(64),
  layer_order: z.array(z.string()),
});
export type ResolvedPolicy = z.infer<typeof ResolvedPolicySchema>;

export const DEFAULT_STRATEGIES: Strategy[] = FallbacksConfigSchema.parse({}).on_refusal;

export function parsePolicyLayer(input: unknown): PolicyLayerInput {
  return PolicyLayerInputSchema.parse(input);
}

export function normalizePolicyDoc(input: unknown): PolicyDoc {
  return PolicyDocSchema.parse(input);
}
