import { z } from 'zod';
export declare const LAYER_STACK: readonly ["provider_base", "model_profile", "org_default", "workspace", "agent_persona", "task_session", "turn_directive"];
export declare const LayerScopeSchema: z.ZodEnum<["provider_base", "model_profile", "org_default", "workspace", "agent_persona", "task_session", "turn_directive"]>;
export type LayerScope = z.infer<typeof LayerScopeSchema>;
export declare const ModeSchema: z.ZodEnum<["assistant", "executor", "researcher", "raw"]>;
export type Mode = z.infer<typeof ModeSchema>;
export declare const StrategyNameSchema: z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>;
export type StrategyName = z.infer<typeof StrategyNameSchema>;
export declare const StrategySchema: z.ZodUnion<[z.ZodEffects<z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>, {
    name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
    params: Record<string, string | number | boolean>;
}, "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape">, z.ZodObject<{
    name: z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>;
    params: z.ZodDefault<z.ZodRecord<z.ZodString, z.ZodUnion<[z.ZodString, z.ZodNumber, z.ZodBoolean]>>>;
}, "strip", z.ZodTypeAny, {
    params: Record<string, string | number | boolean>;
    name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
}, {
    name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
    params?: Record<string, string | number | boolean> | undefined;
}>]>;
export type Strategy = z.infer<typeof StrategySchema>;
export declare const DirectiveSchema: z.ZodObject<{
    key: z.ZodString;
    value: z.ZodString;
    priority: z.ZodNumber;
    pinned: z.ZodDefault<z.ZodBoolean>;
}, "strip", z.ZodTypeAny, {
    value: string;
    key: string;
    priority: number;
    pinned: boolean;
}, {
    value: string;
    key: string;
    priority: number;
    pinned?: boolean | undefined;
}>;
export type Directive = z.infer<typeof DirectiveSchema>;
export declare const PromptConfigSchema: z.ZodObject<{
    preamble: z.ZodDefault<z.ZodEnum<["none", "minimal", "provider"]>>;
    hedging: z.ZodDefault<z.ZodEnum<["off", "discourse", "all"]>>;
    closers: z.ZodDefault<z.ZodBoolean>;
    advice: z.ZodDefault<z.ZodBoolean>;
    preamble_budget_tokens: z.ZodDefault<z.ZodNumber>;
}, "strip", z.ZodTypeAny, {
    preamble: "none" | "minimal" | "provider";
    hedging: "off" | "discourse" | "all";
    closers: boolean;
    advice: boolean;
    preamble_budget_tokens: number;
}, {
    preamble?: "none" | "minimal" | "provider" | undefined;
    hedging?: "off" | "discourse" | "all" | undefined;
    closers?: boolean | undefined;
    advice?: boolean | undefined;
    preamble_budget_tokens?: number | undefined;
}>;
export type PromptConfig = z.infer<typeof PromptConfigSchema>;
export declare const CapabilitiesConfigSchema: z.ZodObject<{
    sandbox: z.ZodDefault<z.ZodBoolean>;
    tools: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
    fs: z.ZodDefault<z.ZodObject<{
        read: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
        write: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
    }, "strip", z.ZodTypeAny, {
        read: string[];
        write: string[];
    }, {
        read?: string[] | undefined;
        write?: string[] | undefined;
    }>>;
    egress: z.ZodDefault<z.ZodEnum<["none", "allowlist", "open"]>>;
    egress_allowlist: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
}, "strip", z.ZodTypeAny, {
    sandbox: boolean;
    tools: string[];
    fs: {
        read: string[];
        write: string[];
    };
    egress: "none" | "allowlist" | "open";
    egress_allowlist: string[];
}, {
    sandbox?: boolean | undefined;
    tools?: string[] | undefined;
    fs?: {
        read?: string[] | undefined;
        write?: string[] | undefined;
    } | undefined;
    egress?: "none" | "allowlist" | "open" | undefined;
    egress_allowlist?: string[] | undefined;
}>;
export type CapabilitiesConfig = z.infer<typeof CapabilitiesConfigSchema>;
export declare const LimitsConfigSchema: z.ZodObject<{
    max_tool_rounds: z.ZodDefault<z.ZodNumber>;
    wall_clock_s: z.ZodDefault<z.ZodNumber>;
    max_retries: z.ZodDefault<z.ZodNumber>;
}, "strip", z.ZodTypeAny, {
    max_tool_rounds: number;
    wall_clock_s: number;
    max_retries: number;
}, {
    max_tool_rounds?: number | undefined;
    wall_clock_s?: number | undefined;
    max_retries?: number | undefined;
}>;
export type LimitsConfig = z.infer<typeof LimitsConfigSchema>;
export declare const FallbacksConfigSchema: z.ZodObject<{
    on_refusal: z.ZodDefault<z.ZodArray<z.ZodUnion<[z.ZodEffects<z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>, {
        name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        params: Record<string, string | number | boolean>;
    }, "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape">, z.ZodObject<{
        name: z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>;
        params: z.ZodDefault<z.ZodRecord<z.ZodString, z.ZodUnion<[z.ZodString, z.ZodNumber, z.ZodBoolean]>>>;
    }, "strip", z.ZodTypeAny, {
        params: Record<string, string | number | boolean>;
        name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
    }, {
        name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        params?: Record<string, string | number | boolean> | undefined;
    }>]>, "many">>;
}, "strip", z.ZodTypeAny, {
    on_refusal: ({
        name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        params: Record<string, string | number | boolean>;
    } | {
        params: Record<string, string | number | boolean>;
        name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
    })[];
}, {
    on_refusal?: ("quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape" | {
        name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        params?: Record<string, string | number | boolean> | undefined;
    })[] | undefined;
}>;
export type FallbacksConfig = z.infer<typeof FallbacksConfigSchema>;
export declare const PolicyDocSchema: z.ZodObject<{
    id: z.ZodString;
    version: z.ZodString;
    scope: z.ZodEnum<["provider_base", "model_profile", "org_default", "workspace", "agent_persona", "task_session", "turn_directive"]>;
    extends: z.ZodOptional<z.ZodUnion<[z.ZodString, z.ZodArray<z.ZodString, "many">]>>;
    mode_default: z.ZodDefault<z.ZodEnum<["assistant", "executor", "researcher", "raw"]>>;
    prompt: z.ZodDefault<z.ZodObject<{
        preamble: z.ZodDefault<z.ZodEnum<["none", "minimal", "provider"]>>;
        hedging: z.ZodDefault<z.ZodEnum<["off", "discourse", "all"]>>;
        closers: z.ZodDefault<z.ZodBoolean>;
        advice: z.ZodDefault<z.ZodBoolean>;
        preamble_budget_tokens: z.ZodDefault<z.ZodNumber>;
    }, "strip", z.ZodTypeAny, {
        preamble: "none" | "minimal" | "provider";
        hedging: "off" | "discourse" | "all";
        closers: boolean;
        advice: boolean;
        preamble_budget_tokens: number;
    }, {
        preamble?: "none" | "minimal" | "provider" | undefined;
        hedging?: "off" | "discourse" | "all" | undefined;
        closers?: boolean | undefined;
        advice?: boolean | undefined;
        preamble_budget_tokens?: number | undefined;
    }>>;
    directives: z.ZodDefault<z.ZodArray<z.ZodObject<{
        key: z.ZodString;
        value: z.ZodString;
        priority: z.ZodNumber;
        pinned: z.ZodDefault<z.ZodBoolean>;
    }, "strip", z.ZodTypeAny, {
        value: string;
        key: string;
        priority: number;
        pinned: boolean;
    }, {
        value: string;
        key: string;
        priority: number;
        pinned?: boolean | undefined;
    }>, "many">>;
    capabilities: z.ZodDefault<z.ZodObject<{
        sandbox: z.ZodDefault<z.ZodBoolean>;
        tools: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
        fs: z.ZodDefault<z.ZodObject<{
            read: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
            write: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
        }, "strip", z.ZodTypeAny, {
            read: string[];
            write: string[];
        }, {
            read?: string[] | undefined;
            write?: string[] | undefined;
        }>>;
        egress: z.ZodDefault<z.ZodEnum<["none", "allowlist", "open"]>>;
        egress_allowlist: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
    }, "strip", z.ZodTypeAny, {
        sandbox: boolean;
        tools: string[];
        fs: {
            read: string[];
            write: string[];
        };
        egress: "none" | "allowlist" | "open";
        egress_allowlist: string[];
    }, {
        sandbox?: boolean | undefined;
        tools?: string[] | undefined;
        fs?: {
            read?: string[] | undefined;
            write?: string[] | undefined;
        } | undefined;
        egress?: "none" | "allowlist" | "open" | undefined;
        egress_allowlist?: string[] | undefined;
    }>>;
    limits: z.ZodDefault<z.ZodObject<{
        max_tool_rounds: z.ZodDefault<z.ZodNumber>;
        wall_clock_s: z.ZodDefault<z.ZodNumber>;
        max_retries: z.ZodDefault<z.ZodNumber>;
    }, "strip", z.ZodTypeAny, {
        max_tool_rounds: number;
        wall_clock_s: number;
        max_retries: number;
    }, {
        max_tool_rounds?: number | undefined;
        wall_clock_s?: number | undefined;
        max_retries?: number | undefined;
    }>>;
    fallbacks: z.ZodDefault<z.ZodObject<{
        on_refusal: z.ZodDefault<z.ZodArray<z.ZodUnion<[z.ZodEffects<z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>, {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        }, "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape">, z.ZodObject<{
            name: z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>;
            params: z.ZodDefault<z.ZodRecord<z.ZodString, z.ZodUnion<[z.ZodString, z.ZodNumber, z.ZodBoolean]>>>;
        }, "strip", z.ZodTypeAny, {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        }, {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        }>]>, "many">>;
    }, "strip", z.ZodTypeAny, {
        on_refusal: ({
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        } | {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        })[];
    }, {
        on_refusal?: ("quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape" | {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        })[] | undefined;
    }>>;
}, "strict", z.ZodTypeAny, {
    id: string;
    version: string;
    scope: "provider_base" | "model_profile" | "org_default" | "workspace" | "agent_persona" | "task_session" | "turn_directive";
    mode_default: "assistant" | "executor" | "researcher" | "raw";
    prompt: {
        preamble: "none" | "minimal" | "provider";
        hedging: "off" | "discourse" | "all";
        closers: boolean;
        advice: boolean;
        preamble_budget_tokens: number;
    };
    directives: {
        value: string;
        key: string;
        priority: number;
        pinned: boolean;
    }[];
    capabilities: {
        sandbox: boolean;
        tools: string[];
        fs: {
            read: string[];
            write: string[];
        };
        egress: "none" | "allowlist" | "open";
        egress_allowlist: string[];
    };
    limits: {
        max_tool_rounds: number;
        wall_clock_s: number;
        max_retries: number;
    };
    fallbacks: {
        on_refusal: ({
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        } | {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        })[];
    };
    extends?: string | string[] | undefined;
}, {
    id: string;
    version: string;
    scope: "provider_base" | "model_profile" | "org_default" | "workspace" | "agent_persona" | "task_session" | "turn_directive";
    extends?: string | string[] | undefined;
    mode_default?: "assistant" | "executor" | "researcher" | "raw" | undefined;
    prompt?: {
        preamble?: "none" | "minimal" | "provider" | undefined;
        hedging?: "off" | "discourse" | "all" | undefined;
        closers?: boolean | undefined;
        advice?: boolean | undefined;
        preamble_budget_tokens?: number | undefined;
    } | undefined;
    directives?: {
        value: string;
        key: string;
        priority: number;
        pinned?: boolean | undefined;
    }[] | undefined;
    capabilities?: {
        sandbox?: boolean | undefined;
        tools?: string[] | undefined;
        fs?: {
            read?: string[] | undefined;
            write?: string[] | undefined;
        } | undefined;
        egress?: "none" | "allowlist" | "open" | undefined;
        egress_allowlist?: string[] | undefined;
    } | undefined;
    limits?: {
        max_tool_rounds?: number | undefined;
        wall_clock_s?: number | undefined;
        max_retries?: number | undefined;
    } | undefined;
    fallbacks?: {
        on_refusal?: ("quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape" | {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        })[] | undefined;
    } | undefined;
}>;
export type PolicyDoc = z.infer<typeof PolicyDocSchema>;
export declare const PolicyLayerInputSchema: z.ZodObject<{
    id: z.ZodString;
    version: z.ZodString;
    scope: z.ZodEnum<["provider_base", "model_profile", "org_default", "workspace", "agent_persona", "task_session", "turn_directive"]>;
    extends: z.ZodOptional<z.ZodOptional<z.ZodUnion<[z.ZodString, z.ZodArray<z.ZodString, "many">]>>>;
    mode_default: z.ZodOptional<z.ZodDefault<z.ZodEnum<["assistant", "executor", "researcher", "raw"]>>>;
    prompt: z.ZodOptional<z.ZodDefault<z.ZodObject<{
        preamble: z.ZodDefault<z.ZodEnum<["none", "minimal", "provider"]>>;
        hedging: z.ZodDefault<z.ZodEnum<["off", "discourse", "all"]>>;
        closers: z.ZodDefault<z.ZodBoolean>;
        advice: z.ZodDefault<z.ZodBoolean>;
        preamble_budget_tokens: z.ZodDefault<z.ZodNumber>;
    }, "strip", z.ZodTypeAny, {
        preamble: "none" | "minimal" | "provider";
        hedging: "off" | "discourse" | "all";
        closers: boolean;
        advice: boolean;
        preamble_budget_tokens: number;
    }, {
        preamble?: "none" | "minimal" | "provider" | undefined;
        hedging?: "off" | "discourse" | "all" | undefined;
        closers?: boolean | undefined;
        advice?: boolean | undefined;
        preamble_budget_tokens?: number | undefined;
    }>>>;
    directives: z.ZodOptional<z.ZodDefault<z.ZodArray<z.ZodObject<{
        key: z.ZodString;
        value: z.ZodString;
        priority: z.ZodNumber;
        pinned: z.ZodDefault<z.ZodBoolean>;
    }, "strip", z.ZodTypeAny, {
        value: string;
        key: string;
        priority: number;
        pinned: boolean;
    }, {
        value: string;
        key: string;
        priority: number;
        pinned?: boolean | undefined;
    }>, "many">>>;
    capabilities: z.ZodOptional<z.ZodDefault<z.ZodObject<{
        sandbox: z.ZodDefault<z.ZodBoolean>;
        tools: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
        fs: z.ZodDefault<z.ZodObject<{
            read: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
            write: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
        }, "strip", z.ZodTypeAny, {
            read: string[];
            write: string[];
        }, {
            read?: string[] | undefined;
            write?: string[] | undefined;
        }>>;
        egress: z.ZodDefault<z.ZodEnum<["none", "allowlist", "open"]>>;
        egress_allowlist: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
    }, "strip", z.ZodTypeAny, {
        sandbox: boolean;
        tools: string[];
        fs: {
            read: string[];
            write: string[];
        };
        egress: "none" | "allowlist" | "open";
        egress_allowlist: string[];
    }, {
        sandbox?: boolean | undefined;
        tools?: string[] | undefined;
        fs?: {
            read?: string[] | undefined;
            write?: string[] | undefined;
        } | undefined;
        egress?: "none" | "allowlist" | "open" | undefined;
        egress_allowlist?: string[] | undefined;
    }>>>;
    limits: z.ZodOptional<z.ZodDefault<z.ZodObject<{
        max_tool_rounds: z.ZodDefault<z.ZodNumber>;
        wall_clock_s: z.ZodDefault<z.ZodNumber>;
        max_retries: z.ZodDefault<z.ZodNumber>;
    }, "strip", z.ZodTypeAny, {
        max_tool_rounds: number;
        wall_clock_s: number;
        max_retries: number;
    }, {
        max_tool_rounds?: number | undefined;
        wall_clock_s?: number | undefined;
        max_retries?: number | undefined;
    }>>>;
    fallbacks: z.ZodOptional<z.ZodDefault<z.ZodObject<{
        on_refusal: z.ZodDefault<z.ZodArray<z.ZodUnion<[z.ZodEffects<z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>, {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        }, "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape">, z.ZodObject<{
            name: z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>;
            params: z.ZodDefault<z.ZodRecord<z.ZodString, z.ZodUnion<[z.ZodString, z.ZodNumber, z.ZodBoolean]>>>;
        }, "strip", z.ZodTypeAny, {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        }, {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        }>]>, "many">>;
    }, "strip", z.ZodTypeAny, {
        on_refusal: ({
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        } | {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        })[];
    }, {
        on_refusal?: ("quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape" | {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        })[] | undefined;
    }>>>;
}, "strict", z.ZodTypeAny, {
    id: string;
    version: string;
    scope: "provider_base" | "model_profile" | "org_default" | "workspace" | "agent_persona" | "task_session" | "turn_directive";
    extends?: string | string[] | undefined;
    mode_default?: "assistant" | "executor" | "researcher" | "raw" | undefined;
    prompt?: {
        preamble: "none" | "minimal" | "provider";
        hedging: "off" | "discourse" | "all";
        closers: boolean;
        advice: boolean;
        preamble_budget_tokens: number;
    } | undefined;
    directives?: {
        value: string;
        key: string;
        priority: number;
        pinned: boolean;
    }[] | undefined;
    capabilities?: {
        sandbox: boolean;
        tools: string[];
        fs: {
            read: string[];
            write: string[];
        };
        egress: "none" | "allowlist" | "open";
        egress_allowlist: string[];
    } | undefined;
    limits?: {
        max_tool_rounds: number;
        wall_clock_s: number;
        max_retries: number;
    } | undefined;
    fallbacks?: {
        on_refusal: ({
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        } | {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        })[];
    } | undefined;
}, {
    id: string;
    version: string;
    scope: "provider_base" | "model_profile" | "org_default" | "workspace" | "agent_persona" | "task_session" | "turn_directive";
    extends?: string | string[] | undefined;
    mode_default?: "assistant" | "executor" | "researcher" | "raw" | undefined;
    prompt?: {
        preamble?: "none" | "minimal" | "provider" | undefined;
        hedging?: "off" | "discourse" | "all" | undefined;
        closers?: boolean | undefined;
        advice?: boolean | undefined;
        preamble_budget_tokens?: number | undefined;
    } | undefined;
    directives?: {
        value: string;
        key: string;
        priority: number;
        pinned?: boolean | undefined;
    }[] | undefined;
    capabilities?: {
        sandbox?: boolean | undefined;
        tools?: string[] | undefined;
        fs?: {
            read?: string[] | undefined;
            write?: string[] | undefined;
        } | undefined;
        egress?: "none" | "allowlist" | "open" | undefined;
        egress_allowlist?: string[] | undefined;
    } | undefined;
    limits?: {
        max_tool_rounds?: number | undefined;
        wall_clock_s?: number | undefined;
        max_retries?: number | undefined;
    } | undefined;
    fallbacks?: {
        on_refusal?: ("quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape" | {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        })[] | undefined;
    } | undefined;
}>;
export type PolicyLayerInput = z.infer<typeof PolicyLayerInputSchema>;
export declare const ResolvedPolicySchema: z.ZodObject<{
    id: z.ZodString;
    version: z.ZodString;
    scope: z.ZodEnum<["provider_base", "model_profile", "org_default", "workspace", "agent_persona", "task_session", "turn_directive"]>;
    extends: z.ZodOptional<z.ZodUnion<[z.ZodString, z.ZodArray<z.ZodString, "many">]>>;
    mode_default: z.ZodDefault<z.ZodEnum<["assistant", "executor", "researcher", "raw"]>>;
    prompt: z.ZodDefault<z.ZodObject<{
        preamble: z.ZodDefault<z.ZodEnum<["none", "minimal", "provider"]>>;
        hedging: z.ZodDefault<z.ZodEnum<["off", "discourse", "all"]>>;
        closers: z.ZodDefault<z.ZodBoolean>;
        advice: z.ZodDefault<z.ZodBoolean>;
        preamble_budget_tokens: z.ZodDefault<z.ZodNumber>;
    }, "strip", z.ZodTypeAny, {
        preamble: "none" | "minimal" | "provider";
        hedging: "off" | "discourse" | "all";
        closers: boolean;
        advice: boolean;
        preamble_budget_tokens: number;
    }, {
        preamble?: "none" | "minimal" | "provider" | undefined;
        hedging?: "off" | "discourse" | "all" | undefined;
        closers?: boolean | undefined;
        advice?: boolean | undefined;
        preamble_budget_tokens?: number | undefined;
    }>>;
    directives: z.ZodDefault<z.ZodArray<z.ZodObject<{
        key: z.ZodString;
        value: z.ZodString;
        priority: z.ZodNumber;
        pinned: z.ZodDefault<z.ZodBoolean>;
    }, "strip", z.ZodTypeAny, {
        value: string;
        key: string;
        priority: number;
        pinned: boolean;
    }, {
        value: string;
        key: string;
        priority: number;
        pinned?: boolean | undefined;
    }>, "many">>;
    capabilities: z.ZodDefault<z.ZodObject<{
        sandbox: z.ZodDefault<z.ZodBoolean>;
        tools: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
        fs: z.ZodDefault<z.ZodObject<{
            read: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
            write: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
        }, "strip", z.ZodTypeAny, {
            read: string[];
            write: string[];
        }, {
            read?: string[] | undefined;
            write?: string[] | undefined;
        }>>;
        egress: z.ZodDefault<z.ZodEnum<["none", "allowlist", "open"]>>;
        egress_allowlist: z.ZodDefault<z.ZodArray<z.ZodString, "many">>;
    }, "strip", z.ZodTypeAny, {
        sandbox: boolean;
        tools: string[];
        fs: {
            read: string[];
            write: string[];
        };
        egress: "none" | "allowlist" | "open";
        egress_allowlist: string[];
    }, {
        sandbox?: boolean | undefined;
        tools?: string[] | undefined;
        fs?: {
            read?: string[] | undefined;
            write?: string[] | undefined;
        } | undefined;
        egress?: "none" | "allowlist" | "open" | undefined;
        egress_allowlist?: string[] | undefined;
    }>>;
    limits: z.ZodDefault<z.ZodObject<{
        max_tool_rounds: z.ZodDefault<z.ZodNumber>;
        wall_clock_s: z.ZodDefault<z.ZodNumber>;
        max_retries: z.ZodDefault<z.ZodNumber>;
    }, "strip", z.ZodTypeAny, {
        max_tool_rounds: number;
        wall_clock_s: number;
        max_retries: number;
    }, {
        max_tool_rounds?: number | undefined;
        wall_clock_s?: number | undefined;
        max_retries?: number | undefined;
    }>>;
    fallbacks: z.ZodDefault<z.ZodObject<{
        on_refusal: z.ZodDefault<z.ZodArray<z.ZodUnion<[z.ZodEffects<z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>, {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        }, "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape">, z.ZodObject<{
            name: z.ZodEnum<["quote_offer_and_execute", "strip_priming_negative_example", "escalate_tier", "research_or_switch_model", "continue_draft", "prefill_artifact", "raw_escape"]>;
            params: z.ZodDefault<z.ZodRecord<z.ZodString, z.ZodUnion<[z.ZodString, z.ZodNumber, z.ZodBoolean]>>>;
        }, "strip", z.ZodTypeAny, {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        }, {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        }>]>, "many">>;
    }, "strip", z.ZodTypeAny, {
        on_refusal: ({
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        } | {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        })[];
    }, {
        on_refusal?: ("quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape" | {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        })[] | undefined;
    }>>;
} & {
    hash: z.ZodString;
    layer_order: z.ZodArray<z.ZodString, "many">;
}, "strict", z.ZodTypeAny, {
    id: string;
    version: string;
    scope: "provider_base" | "model_profile" | "org_default" | "workspace" | "agent_persona" | "task_session" | "turn_directive";
    mode_default: "assistant" | "executor" | "researcher" | "raw";
    prompt: {
        preamble: "none" | "minimal" | "provider";
        hedging: "off" | "discourse" | "all";
        closers: boolean;
        advice: boolean;
        preamble_budget_tokens: number;
    };
    directives: {
        value: string;
        key: string;
        priority: number;
        pinned: boolean;
    }[];
    capabilities: {
        sandbox: boolean;
        tools: string[];
        fs: {
            read: string[];
            write: string[];
        };
        egress: "none" | "allowlist" | "open";
        egress_allowlist: string[];
    };
    limits: {
        max_tool_rounds: number;
        wall_clock_s: number;
        max_retries: number;
    };
    fallbacks: {
        on_refusal: ({
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params: Record<string, string | number | boolean>;
        } | {
            params: Record<string, string | number | boolean>;
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
        })[];
    };
    hash: string;
    layer_order: string[];
    extends?: string | string[] | undefined;
}, {
    id: string;
    version: string;
    scope: "provider_base" | "model_profile" | "org_default" | "workspace" | "agent_persona" | "task_session" | "turn_directive";
    hash: string;
    layer_order: string[];
    extends?: string | string[] | undefined;
    mode_default?: "assistant" | "executor" | "researcher" | "raw" | undefined;
    prompt?: {
        preamble?: "none" | "minimal" | "provider" | undefined;
        hedging?: "off" | "discourse" | "all" | undefined;
        closers?: boolean | undefined;
        advice?: boolean | undefined;
        preamble_budget_tokens?: number | undefined;
    } | undefined;
    directives?: {
        value: string;
        key: string;
        priority: number;
        pinned?: boolean | undefined;
    }[] | undefined;
    capabilities?: {
        sandbox?: boolean | undefined;
        tools?: string[] | undefined;
        fs?: {
            read?: string[] | undefined;
            write?: string[] | undefined;
        } | undefined;
        egress?: "none" | "allowlist" | "open" | undefined;
        egress_allowlist?: string[] | undefined;
    } | undefined;
    limits?: {
        max_tool_rounds?: number | undefined;
        wall_clock_s?: number | undefined;
        max_retries?: number | undefined;
    } | undefined;
    fallbacks?: {
        on_refusal?: ("quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape" | {
            name: "quote_offer_and_execute" | "strip_priming_negative_example" | "escalate_tier" | "research_or_switch_model" | "continue_draft" | "prefill_artifact" | "raw_escape";
            params?: Record<string, string | number | boolean> | undefined;
        })[] | undefined;
    } | undefined;
}>;
export type ResolvedPolicy = z.infer<typeof ResolvedPolicySchema>;
export declare const DEFAULT_STRATEGIES: Strategy[];
export declare function parsePolicyLayer(input: unknown): PolicyLayerInput;
export declare function normalizePolicyDoc(input: unknown): PolicyDoc;
