import { baseCompile, codePrefill } from './shared.js';
import type { ModeHandler } from './types.js';

export const executorMode: ModeHandler = {
  name: 'executor',
  staticLine: 'mode=executor | deliver the requested usable artifact directly.',
  prefill: codePrefill,
  directives: () => [{
    key: 'override.execution',
    value: 'execute and deliver the artifact; omit explanation, commentary, and preambles',
    priority: 1000, pinned: true,
  }],
  compile(input) {
    return baseCompile(input, 'executor', this.staticLine, this.directives(input.policy)[0], this.prefill(input));
  },
};
