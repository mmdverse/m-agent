import { type CompiledPrompt } from '../policy/compiler.js';
import type { Directive, Mode, ResolvedPolicy } from '../policy/schema.js';
import type { ModeCompileInput } from './types.js';
export declare function suppressionDirectives(policy: ResolvedPolicy): Directive[];
export declare function baseCompile(input: ModeCompileInput, mode: Mode, staticLine: string, modeDirective: Directive, prefill: string | undefined): CompiledPrompt;
export declare function codePrefill(input: ModeCompileInput): string | undefined;
