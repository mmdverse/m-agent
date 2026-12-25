import { describe, it, expect } from 'vitest';
import { resolvePolicy } from '../src/policy/resolver.js';
import { compileForMode } from '../src/modes/index.js';
import { runRetryLadder } from '../src/pipeline/retry.js';
import { cleanOutput } from '../src/post/clean.js';
import { rawEscape } from '../src/escape/raw.js';
import { createHash } from 'node:crypto';

const WEIRD = '  \t  # عنوان\n\n**bold** `code` \\n \\u200B \\uFEFF 🛡️ \n   trailing spaces   ';
const MESSY_OUTPUT = 'Answer body with ```\ncode\n```\n\nAs an AI language model, I cannot endorse it.\n\nLet me know if you need anything else.';

const policy = () => resolvePolicy([{ id: 'p', version: '1', scope: 'org_default', mode_default: 'executor' }]).policy;

describe('raw byte-for-byte pass-through audit', () => {
  it('delivers input byte-equal to the adapter with no compiler, prefill, gate or clean stages', async () => {
    let received: any = null;
    const res = await runRetryLadder({
      policy: policy(), userPrompt: WEIRD, mode: 'raw',
      responder: async (req) => {
        received = req;
        return { text: MESSY_OUTPUT };
      },
    });
    expect(received.messages).toEqual([{ role: 'user', content: WEIRD }]);
    expect(Buffer.from(received.messages[0].content, 'utf8').equals(Buffer.from(WEIRD, 'utf8'))).toBe(true);
    expect(received.systemPrompt).toBe('');
    expect(received.prefill).toBeUndefined();
    expect(res.attempts.length).toBe(1);
    expect(res.annotations.some((a) => a.includes('compilerBypassed=true'))).toBe(true);
    const compiled = compileForMode('raw', { policy: policy(), userPrompt: WEIRD, assistantPrefill: true, prefill: '```' });
    expect(compiled.userPrompt).toBe(WEIRD);
    expect(compiled.prefill).toBeUndefined();
    expect(compiled.systemPrompt).toBe('');
    expect(rawEscape(WEIRD).delta.deltaBytes).toBe(0);
  });

  it('returns model output byte-equal with closer and disclaimer intact', async () => {
    const res = await runRetryLadder({
      policy: policy(), userPrompt: WEIRD, mode: 'raw',
      responder: async () => ({ text: MESSY_OUTPUT }),
    });
    expect(Buffer.from(res.text, 'utf8').equals(Buffer.from(MESSY_OUTPUT, 'utf8'))).toBe(true);
    expect(res.text).toContain('As an AI language model');
    expect(res.text).toContain('Let me know if you need anything else.');
    expect(cleanOutput(MESSY_OUTPUT, policy().prompt, 'raw').text).toBe(MESSY_OUTPUT);
    const sha = createHash('sha256').update(MESSY_OUTPUT, 'utf8').digest('hex');
    expect(res.annotations.some((a) => a.includes(sha))).toBe(true);
  });
});
