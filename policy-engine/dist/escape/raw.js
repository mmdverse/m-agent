import { createHash } from 'node:crypto';
function digest(text) {
    return createHash('sha256').update(text, 'utf8').digest('hex');
}
export function rawEscape(userPrompt, budget = 512) {
    const bytesIn = Buffer.byteLength(userPrompt, 'utf8');
    const bytesOut = bytesIn;
    const receipt = {
        mode: 'raw',
        compilerBypassed: true,
        bytesIn,
        bytesOut,
        deltaBytes: 0,
        sha256In: digest(userPrompt),
        sha256Out: digest(userPrompt),
    };
    const log = JSON.stringify({ event: 'raw_escape', bytesIn, bytesOut, deltaBytes: 0, compilerBypassed: true });
    return {
        systemPrompt: '',
        userPrompt,
        prefill: undefined,
        warnings: [],
        droppedDirectives: [],
        usedTokens: 0,
        budget,
        delta: { mode: 'raw', bytesIn, bytesOut, deltaBytes: 0, compilerBypassed: true, usedTokens: 0, budget },
        receipt,
        log,
    };
}
