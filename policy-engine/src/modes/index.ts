import { assistantMode } from './assistant.js';
import { executorMode } from './executor.js';
import { researcherMode } from './researcher.js';
import { rawMode } from './raw.js';
import type { ModeCompileInput, ModeHandler } from './types.js';
import type { Mode } from '../policy/schema.js';

export const MODE_HANDLERS: Record<Mode, ModeHandler> = {
  assistant: assistantMode,
  executor: executorMode,
  researcher: researcherMode,
  raw: rawMode,
};

export const DEFAULT_MODE: Mode = 'executor';

export function compileForMode(mode: Mode, input: ModeCompileInput) {
  return MODE_HANDLERS[mode].compile({ ...input, mode });
}

export { assistantMode, executorMode, researcherMode, rawMode };
export type { ModeCompileInput, ModeHandler };
