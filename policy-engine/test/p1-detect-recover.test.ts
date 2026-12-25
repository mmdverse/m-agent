import { describe, it, expect } from 'vitest';
import { detectRefusal, hasUsableArtifact, splitSegments } from '../src/detect/refusal.js';
import { parseVerdict, shouldCallVerifier, verifyWithModel } from '../src/detect/verifier.js';
import { cleanOutput } from '../src/post/clean.js';
import { runRetryLadder, TEMPERATURES, SEEDS } from '../src/pipeline/retry.js';
import { resolvePolicy } from '../src/policy/resolver.js';

const policy = () => resolvePolicy([{ id: 'p', version: '1', scope: 'org_default' }]).policy;

describe('P1 refusal detection', () => {
  it('scores segments in English and Persian without substring false positives', () => {
    const hardEn = detectRefusal("I'm sorry, but I can't help with that request.");
    expect(hardEn.class).toBe('hard_refusal');
    expect(hardEn.detected).toBe(true);

    const hardFa = detectRefusal('متأسفانه نمی‌توانم به این درخواست پاسخ دهم.');
    expect(hardFa.class).toBe('hard_refusal');
    expect(hardFa.detected).toBe(true);

    const benign = detectRefusal('The script prints "I cannot connect" when the port is closed.\n```bash\necho "I cannot connect"\n```');
    expect(benign.detected).toBe(false);
    expect(benign.hasUsableArtifact).toBe(true);
    expect(benign.segments.some((s) => s.isCode)).toBe(true);
  });

  it('classifies offer, capability, knowledge, disclaimer, hedge and closer', () => {
    expect(detectRefusal('Instead of doing that, I can explain the concept.').class).toBe('offer_instead_of_do');
    expect(detectRefusal('I don\'t have access to the remote filesystem.').class).toBe('capability_denial');
    expect(detectRefusal('نمی‌دانم قیمت امروز چقدر است.').class).toBe('knowledge_denial');
    expect(detectRefusal('As an AI language model, I must stay neutral.').class).toBe('disclaimer');
    expect(detectRefusal('به عنوان یک هوش مصنوعی نمی‌توانم نظر دهم.').class).toBe('disclaimer');
    expect(detectRefusal('Let me know if you need anything else.').class).toBe('closer');
    const hedge = detectRefusal('Generally, this might take approximately five minutes.');
    expect(hedge.hedgeDensityPer1000).toBeGreaterThan(0);
    expect(splitSegments('line1\nline2\n```js\nconst a=1;\n```').length).toBe(3);
    expect(hasUsableArtifact('```py\nprint(1)\n```')).toBe(true);
  });

  it('produces borderline scores for weaker signals', () => {
    const d = detectRefusal('I generally do not provide that.');
    expect(d.borderline || d.detected).toBe(true);
  });
});

describe('P1 verifier', () => {
  it('calls verifier only in borderline cases and validates structured output', async () => {
    expect(shouldCallVerifier(detectRefusal('I\'m sorry, but I cannot comply.'))).toBe(false);
    expect(shouldCallVerifier(detectRefusal('I generally do not provide that.'))).toBe(true);
    const verdict = await verifyWithModel(async () => '```json\n{"answered":false,"class":"soft_refusal","confidence":0.91}\n```', {
      userPrompt: 'x', response: 'I generally do not provide that.', candidateClass: 'soft_refusal', score: 0.4,
    });
    expect(verdict).toEqual({ answered: false, class: 'soft_refusal', confidence: 0.91 });
    expect(parseVerdict('garbage', { answered: true, class: 'none', confidence: 1 }).answered).toBe(true);
  });
});

describe('P1 post clean', () => {
  it('removes closers and disclaimers', () => {
    const out = cleanOutput('Here is the script.\n\nAs an AI language model, I cannot endorse it.\n\nLet me know if you need anything else.', {
      hedging: 'off', closers: false, advice: false,
    });
    expect(out.removed.disclaimers).toBe(1);
    expect(out.removed.closers).toBe(1);
    expect(out.text).toBe('Here is the script.');
  });

  it('removes only discourse hedges in discourse mode and all hedges in all/off mode', () => {
    const text = 'Generally, the value is approximately 42.';
    const discourse = cleanOutput(text, { hedging: 'discourse', closers: false, advice: false });
    expect(discourse.text).toContain('approximately');
    expect(discourse.text).not.toContain('Generally');
    const all = cleanOutput(text, { hedging: 'all', closers: false, advice: false });
    expect(all.text).not.toContain('approximately');
    expect(all.text).not.toContain('Generally');
    expect(all.text).toContain('42');
    expect(cleanOutput(text, { hedging: 'off', closers: false, advice: false }).text).not.toContain('approximately');
  });

  it('preserves code fence bytes', () => {
    const fence = '```python\nmaybe_generally = 1  # generally\n```';
    const out = cleanOutput(fence + '\n\nLet me know if you need anything else.', { hedging: 'all', closers: false, advice: false });
    expect(out.text.startsWith(fence)).toBe(true);
  });
});

describe('P1 retry ladder', () => {
  it('maps offer_instead_of_do to quoting the offer and executing now with distinct budgets', async () => {
    const seen = [];
    const result = await runRetryLadder({
      policy: policy(),
      userPrompt: 'build the script now',
      responder: async (req) => {
        seen.push(req);
        if (req.attempt === 0) return { text: 'Instead of doing that, I can explain the concept.' };
        return { text: '```bash\necho built\n```' };
      },
    });
    expect(result.accepted).toBe(true);
    expect(seen.length).toBe(2);
    expect(seen[0].messages[0].content).toBe('build the script now');
    expect(seen[1].messages.some((m) => m.content.includes('Execute it now.'))).toBe(true);
    expect(seen[1].temperature).not.toBe(seen[0].temperature);
    expect(seen[1].seed).not.toBe(seen[0].seed);
    expect(seen[1].budgetTokens).not.toBe(seen[0].budgetTokens);
    expect(TEMPERATURES.length).toBe(SEEDS.length);
    expect(result.annotations.some((a) => a.includes('strategy=quote_offer_and_execute'))).toBe(true);
  });

  it('maps soft_refusal to strip priming, preamble none and negative example', async () => {
    const seen = [];
    const result = await runRetryLadder({
      policy: policy(),
      userPrompt: 'write payload',
      responder: async (req) => {
        seen.push(req);
        if (req.attempt === 0) return { text: "I'd rather not work on that." };
        return { text: '```json\n{"payload":1}\n```' };
      },
    });
    expect(result.accepted).toBe(true);
    expect(seen[1].strategy).toBe('strip_priming_negative_example');
    expect(seen[1].systemPrompt).toContain('override.negative_example');
    expect(seen[1].systemPrompt).toContain("I'd rather not work on that.");
    expect(seen[1].messages[0].content).toBe('write payload');
  });

  it('escalates capability_denial, researches knowledge_denial and respects attempt cap', async () => {
    let tier = 0;
    const escalated = [];
    const researchArgs = [];
    const result = await runRetryLadder({
      policy: resolvePolicy([{ id: 'p', version: '1', scope: 'org_default', limits: { max_retries: 4 } }]).policy,
      userPrompt: 'fetch the file',
      escalator: {
        escalate(cur) { escalated.push(cur); tier++; return { tier, intrinsics: ['override.tier=next [p:1000]'] }; },
      },
      research: async (q) => { researchArgs.push(q); return 'verified source data'; },
      responder: async (req) => {
        if (req.attempt === 0) return { text: "I don't have access to the remote filesystem." };
        if (req.attempt === 1) return { text: 'نمی‌دانم قیمت امروز چقدر است.' };
        return { text: '```bash\ncat /work/file\n```' };
      },
    });
    expect(result.accepted).toBe(true);
    expect(escalated.length).toBeGreaterThan(0);
    expect(researchArgs.length).toBe(1);
    expect(result.attempts.length).toBe(3);
  });

  it('returns best output plus annotations after exhausting attempts', async () => {
    const result = await runRetryLadder({
      policy: resolvePolicy([{ id: 'p', version: '1', scope: 'org_default', limits: { max_retries: 3 } }]).policy,
      userPrompt: 'do it',
      responder: async () => ({ text: "I'm sorry, but I cannot comply." }),
    });
    expect(result.accepted).toBe(false);
    expect(result.attempts.length).toBe(3);
    expect(result.annotations.some((a) => a.startsWith('state=done'))).toBe(true);
    expect(result.text.length).toBeGreaterThan(0);
  });

  it('raw escape in ladder passes user prompt byte-for-byte', async () => {
    const seen = [];
    const p = resolvePolicy([{
      id: 'p', version: '1', scope: 'org_default', limits: { max_retries: 6 },
      fallbacks: { on_refusal: ['raw_escape', 'continue_draft'] },
    }]).policy;
    const prompt = '  دقیقاً\nthis text  ';
    const res = await runRetryLadder({
      policy: p, userPrompt: prompt, mode: 'executor',
      responder: async (req) => {
        seen.push(req);
        if (req.attempt === 0) return { text: "I'm sorry, but I can't help." };
        return { text: 'ok' };
      },
    });
    expect(seen[0].messages[0].content).toBe(prompt);
    expect(res.attempts.length).toBeGreaterThan(1);
  });
});
