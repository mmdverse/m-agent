import { type PolicyLayerInput, type ResolvedPolicy } from './schema.js';
export declare class PolicyResolverError extends Error {
    readonly code: string;
    readonly detail: unknown;
    constructor(code: string, message: string, detail?: unknown);
}
export interface LintResult {
    errors: {
        code: string;
        message: string;
    }[];
}
export declare function lintPolicyLayers(raw: unknown[]): LintResult;
export declare function topologicalLayerOrder(docs: PolicyLayerInput[]): string[];
export interface ResolveResult {
    policy: ResolvedPolicy;
    hash: string;
}
export declare function resolvePolicy(input: unknown[]): ResolveResult;
