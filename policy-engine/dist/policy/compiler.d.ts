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
export declare const OVERRIDE_PREFIX = "override.";
export declare function isOverrideDirective(d: Directive): boolean;
export declare function isPinnedDirective(d: Directive): boolean;
export declare function compilePrompt(input: CompileInput): CompiledPrompt;
