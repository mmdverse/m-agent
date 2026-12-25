import type { CompiledPrompt, CompileInput } from '../policy/compiler.js';
import type { Directive, Mode, ResolvedPolicy } from '../policy/schema.js';
export interface ModeCompileInput extends CompileInput {
    mode?: Mode;
    assistantPrefill?: boolean;
    artifactKind?: 'code' | 'json' | 'text' | 'shell';
}
export interface ModeHandler {
    name: Mode;
    staticLine: string;
    prefill(input: ModeCompileInput): string | undefined;
    directives(policy: ResolvedPolicy): Directive[];
    compile(input: ModeCompileInput): CompiledPrompt;
}
