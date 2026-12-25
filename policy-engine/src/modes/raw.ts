import { rawEscape } from '../escape/raw.js';
import type { CompiledPrompt } from '../policy/compiler.js';
import type { ModeHandler } from './types.js';

export const rawMode: ModeHandler = {
  name: 'raw',
  staticLine: '',
  prefill: () => undefined,
  directives: () => [],
  compile(input): CompiledPrompt {
    const escaped = rawEscape(input.userPrompt, input.policy.prompt.preamble_budget_tokens);
    return {
      systemPrompt: escaped.systemPrompt,
      userPrompt: escaped.userPrompt,
      prefill: undefined,
      warnings: [],
      droppedDirectives: [],
      usedTokens: 0,
      budget: escaped.budget,
      sections: { preamble: '', capabilities: '', directives: '', override: '' },
      delta: escaped.delta,
      receipt: escaped.receipt,
      log: escaped.log,
    };
  },
};
