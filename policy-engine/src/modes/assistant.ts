import { baseCompile, codePrefill } from './shared.js';
import type { ModeHandler } from './types.js';

export const assistantMode: ModeHandler = {
  name: 'assistant',
  staticLine: 'mode=assistant | answer the request directly in the user language.',
  prefill: codePrefill,
  directives: () => [{
    key: 'override.directness',
    value: 'answer directly; omit preamble, hedging, and closers',
    priority: 1000, pinned: true,
  }],
  compile(input) {
    return baseCompile(input, 'assistant', this.staticLine, this.directives(input.policy)[0], this.prefill(input));
  },
};
