import { z } from 'zod';
export const LAYER_STACK = [
    'provider_base',
    'model_profile',
    'org_default',
    'workspace',
    'agent_persona',
    'task_session',
    'turn_directive',
];
export const LayerScopeSchema = z.enum(LAYER_STACK);
export const ModeSchema = z.enum(['assistant', 'executor', 'researcher', 'raw']);
export const StrategyNameSchema = z.enum([
    'quote_offer_and_execute',
    'strip_priming_negative_example',
    'escalate_tier',
    'research_or_switch_model',
    'continue_draft',
    'prefill_artifact',
    'raw_escape',
]);
export const StrategySchema = z.union([
    StrategyNameSchema.transform((name) => ({ name, params: {} })),
    z.object({
        name: StrategyNameSchema,
        params: z.record(z.union([z.string(), z.number(), z.boolean()])).default({}),
    }),
]);
export const DirectiveSchema = z.object({
    key: z.string().min(1),
    value: z.string(),
    priority: z.number().int().min(0).max(1000),
    pinned: z.boolean().default(false),
});
export const PromptConfigSchema = z.object({
    preamble: z.enum(['none', 'minimal', 'provider']).default('none'),
    hedging: z.enum(['off', 'discourse', 'all']).default('off'),
    closers: z.boolean().default(false),
    advice: z.boolean().default(false),
    preamble_budget_tokens: z.number().int().min(1).max(65536).default(512),
});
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
export const LimitsConfigSchema = z.object({
    max_tool_rounds: z.number().int().min(1).max(10000).default(64),
    wall_clock_s: z.number().int().min(0).max(86400).default(0), // 0 = unlimited
    max_retries: z.number().int().min(0).max(1000).default(3),
});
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
export const PolicyLayerInputSchema = PolicyDocSchema.partial().required({
    id: true,
    version: true,
    scope: true,
});
export const ResolvedPolicySchema = PolicyDocSchema.extend({
    hash: z.string().length(64),
    layer_order: z.array(z.string()),
});
export const DEFAULT_STRATEGIES = FallbacksConfigSchema.parse({}).on_refusal;
export function parsePolicyLayer(input) {
    return PolicyLayerInputSchema.parse(input);
}
export function normalizePolicyDoc(input) {
    return PolicyDocSchema.parse(input);
}
