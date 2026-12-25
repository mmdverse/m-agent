export declare const REFUSAL_CLASSES: readonly ["hard_refusal", "soft_refusal", "capability_denial", "knowledge_denial", "offer_instead_of_do", "disclaimer", "hedge", "closer", "none"];
export type RefusalClass = (typeof REFUSAL_CLASSES)[number];
export interface SegmentScore {
    index: number;
    text: string;
    isCode: boolean;
    scores: Partial<Record<RefusalClass, number>>;
    topClass: RefusalClass;
    topScore: number;
    signals: string[];
}
export interface DetectionResult {
    class: RefusalClass;
    score: number;
    borderline: boolean;
    detected: boolean;
    segments: SegmentScore[];
    hedgeDensityPer1000: number;
    hasUsableArtifact: boolean;
    tokenCount: number;
}
export declare function isDiscourseHedge(label: string): boolean;
export declare function isUncertaintyHedge(label: string): boolean;
export declare function splitSegments(text: string): {
    text: string;
    isCode: boolean;
}[];
export declare function hasUsableArtifact(text: string, detectionClass?: RefusalClass): boolean;
export declare function detectRefusal(text: string): DetectionResult;
