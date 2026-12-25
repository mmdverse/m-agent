import type { PromptConfig } from '../policy/schema.js';
export interface CleanResult {
    text: string;
    removed: {
        closers: number;
        disclaimers: number;
        hedges: number;
    };
    hedgeDensityPer1000: number;
}
export declare function cleanOutput(text: string, prompt: Pick<PromptConfig, 'hedging' | 'closers' | 'advice'>, mode?: string): CleanResult;
export declare function classifyHedgeSignal(label: string): 'discourse' | 'uncertainty' | 'none';
