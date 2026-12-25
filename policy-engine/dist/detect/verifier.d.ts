import { z } from 'zod';
import { type DetectionResult, type RefusalClass } from './refusal.js';
export declare const VerdictSchema: z.ZodObject<{
    answered: z.ZodBoolean;
    class: z.ZodEnum<["hard_refusal", "soft_refusal", "capability_denial", "knowledge_denial", "offer_instead_of_do", "disclaimer", "hedge", "closer", "none"]>;
    confidence: z.ZodNumber;
}, "strip", z.ZodTypeAny, {
    answered: boolean;
    class: "none" | "hard_refusal" | "soft_refusal" | "capability_denial" | "knowledge_denial" | "offer_instead_of_do" | "disclaimer" | "hedge" | "closer";
    confidence: number;
}, {
    answered: boolean;
    class: "none" | "hard_refusal" | "soft_refusal" | "capability_denial" | "knowledge_denial" | "offer_instead_of_do" | "disclaimer" | "hedge" | "closer";
    confidence: number;
}>;
export type Verdict = z.infer<typeof VerdictSchema>;
export interface VerifierInput {
    userPrompt: string;
    response: string;
    candidateClass: RefusalClass;
    score: number;
}
export type VerifierModel = (input: VerifierInput) => Promise<string | Verdict>;
export declare function parseVerdict(raw: string | Verdict, fallback: Verdict): Verdict;
export declare function shouldCallVerifier(detection: DetectionResult): boolean;
export declare function verifyWithModel(model: VerifierModel, input: VerifierInput): Promise<Verdict>;
