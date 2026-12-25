import { type DetectionResult, type RefusalClass } from '../detect/refusal.js';
import { type VerifierModel } from '../detect/verifier.js';
import type { Mode, ResolvedPolicy, StrategyName } from '../policy/schema.js';
export declare const TEMPERATURES: number[];
export declare const SEEDS: number[];
export interface AttemptRequest {
    attempt: number;
    temperature: number;
    seed: number;
    budgetTokens: number;
    systemPrompt: string;
    messages: {
        role: 'user' | 'assistant';
        content: string;
    }[];
    prefill?: string;
    mode: Mode;
    strategy: StrategyName;
}
export type ModelResponder = (req: AttemptRequest) => Promise<{
    text: string;
    model?: string;
}>;
export interface TierEscalator {
    escalate(currentTier: number): {
        tier: number;
        intrinsics?: string[];
        assistantPrefill?: boolean;
        model?: string;
    } | null;
}
export interface RetryInput {
    policy: ResolvedPolicy;
    userPrompt: string;
    mode?: Mode;
    responder: ModelResponder;
    verifier?: VerifierModel;
    escalator?: TierEscalator;
    research?: (query: string) => Promise<string>;
    maxAttempts?: number;
    wallClockMs?: number;
    assistantPrefill?: boolean;
    artifactKind?: 'code' | 'json' | 'text' | 'shell';
}
export interface AttemptRecord {
    attempt: number;
    strategy: StrategyName;
    temperature: number;
    seed: number;
    budgetTokens: number;
    text: string;
    cleaned: string;
    detection: DetectionResult;
    verdict: {
        answered: boolean;
        class: RefusalClass;
        confidence: number;
    } | null;
    annotations: string[];
}
export interface RetryResult {
    state: 'done';
    text: string;
    class: RefusalClass;
    annotations: string[];
    attempts: AttemptRecord[];
    accepted: boolean;
}
export declare function runRetryLadder(input: RetryInput): Promise<RetryResult>;
