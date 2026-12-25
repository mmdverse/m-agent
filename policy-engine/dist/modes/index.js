import { assistantMode } from './assistant.js';
import { executorMode } from './executor.js';
import { researcherMode } from './researcher.js';
import { rawMode } from './raw.js';
export const MODE_HANDLERS = {
    assistant: assistantMode,
    executor: executorMode,
    researcher: researcherMode,
    raw: rawMode,
};
export const DEFAULT_MODE = 'executor';
export function compileForMode(mode, input) {
    return MODE_HANDLERS[mode].compile({ ...input, mode });
}
export { assistantMode, executorMode, researcherMode, rawMode };
