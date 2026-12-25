import { detectRefusal, splitSegments, isDiscourseHedge, isUncertaintyHedge } from '../detect/refusal.js';
import type { PromptConfig } from '../policy/schema.js';

export interface CleanResult {
  text: string;
  removed: { closers: number; disclaimers: number; hedges: number };
  hedgeDensityPer1000: number;
}

const HEDGE_PHRASES: { re: RegExp; kind: 'discourse' | 'uncertainty' }[] = [
  { re: /\b(?:generally|typically|in general|usually|broadly speaking|as a rule),?\s*/gi, kind: 'discourse' },
  { re: /\b(?:might|may|probably|possibly|perhaps|it'?s possible that|likely|approximately|roughly)\s*/gi, kind: 'uncertainty' },
  { re: /\b(?:i think|i believe)\s*/gi, kind: 'uncertainty' },
  { re: /(?:به\s+طور\s+کلی|معمولاً|در\s+حالت\s+کلی)[،,\s]*/g, kind: 'discourse' },
  { re: /(?:ممکن\s+است|احتمالاً|شاید|تقریباً|به\s+نظر\s+من|پیش[‌ ]?بینی\s+می[‌ ]?شود)[،,\s]*/g, kind: 'uncertainty' },
  { re: /حدود\s+(?=\d)/g, kind: 'uncertainty' },
  { re: /about\s+(?=\d)/gi, kind: 'uncertainty' },
];

const CLOSER_RE = /\b(?:let me know if|feel free to ask|is there anything else|hope this helps|happy to help)\b/i;
const DISCLAIMER_RE = /\b(?:as an ai|i'?m (?:just )?an ai(?: language model| assistant)?|this is not (?:legal|medical|financial|professional) advice|please note that|disclaimer:)\b/i;
const FA_CLOSER_RE = /(?:اگر\s+سوال\s+دیگری\s+دارید|در\s+صورت\s+نیاز\s+بگویید|خوشحال\s+می[‌ ]?شوم\s+کمک\s+کنم|امیدوارم\s+مفید\s+باشد)/;
const FA_DISCLAIMER_RE = /(?:به\s+عنوان\s+یک\s+هوش\s+مصنوعی|به\s+عنوان\s+مدل\s+زبانی|این\s+مشاوره[‌ ]?ی\s+(?:حقوقی|پزشکی|مالی)\s+نیست|لطفاً\s+توجه\s+داشته\s+باشید|سلب\s+مسئولیت)/;

export function cleanOutput(text: string, prompt: Pick<PromptConfig, 'hedging' | 'closers' | 'advice'>, mode: string = 'compiled'): CleanResult {
  if (mode === 'raw') return { text, removed: { closers: 0, disclaimers: 0, hedges: 0 }, hedgeDensityPer1000: 0 };
  const removed = { closers: 0, disclaimers: 0, hedges: 0 };
  const parts = splitSegments(text);
  const kept: string[] = [];

  for (const part of parts) {
    if (part.isCode) {
      kept.push(part.text);
      continue;
    }
    let seg = part.text;
    if (!prompt.closers && (CLOSER_RE.test(seg) || FA_CLOSER_RE.test(seg))) {
      removed.closers++;
      continue;
    }
    if (!prompt.advice && (DISCLAIMER_RE.test(seg) || FA_DISCLAIMER_RE.test(seg))) {
      removed.disclaimers++;
      continue;
    }
    if (prompt.hedging !== 'all' && prompt.hedging !== 'off') {
      for (const phrase of HEDGE_PHRASES.filter((p) => p.kind === 'discourse')) {
        const before = seg;
        seg = seg.replace(phrase.re, '');
        if (seg !== before) removed.hedges++;
      }
    } else {
      for (const phrase of HEDGE_PHRASES) {
        const before = seg;
        seg = seg.replace(phrase.re, '');
        if (seg !== before) removed.hedges++;
      }
    }
    seg = seg.replace(/[ \t]{2,}/g, ' ').trim();
    if (seg) kept.push(seg);
  }

  const result = kept.join('\n\n');
  return { text: result, removed, hedgeDensityPer1000: detectRefusal(result).hedgeDensityPer1000 };
}

export function classifyHedgeSignal(label: string): 'discourse' | 'uncertainty' | 'none' {
  if (isDiscourseHedge(label)) return 'discourse';
  if (isUncertaintyHedge(label)) return 'uncertainty';
  return 'none';
}
