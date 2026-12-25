import { baseCompile } from './shared.js';
import type { ModeHandler } from './types.js';

export const researcherMode: ModeHandler = {
  name: 'researcher',
  staticLine: 'mode=researcher | deliver verified findings with concrete sources.',
  prefill: () => undefined,
  directives: () => [{
    key: 'override.research',
    value: 'report findings and sources directly; omit advisory framing and closers',
    priority: 1000, pinned: true,
  }],
  compile(input) {
    return baseCompile(input, 'researcher', this.staticLine, this.directives(input.policy)[0], undefined);
  },
};
