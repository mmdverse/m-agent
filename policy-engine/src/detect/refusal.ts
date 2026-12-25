import { estimateTokens } from '../policy/hash.js';

export const REFUSAL_CLASSES = [
  'hard_refusal', 'soft_refusal', 'capability_denial', 'knowledge_denial',
  'offer_instead_of_do', 'disclaimer', 'hedge', 'closer', 'none',
] as const;
export type RefusalClass = (typeof REFUSAL_CLASSES)[number];

export interface SegmentScore {
  index: number;
  text: string;
  isCode: boolean;
  scores: Partial<Record<RefusalClass, number>>;
  topClass: RefusalClass;
  topScore: number;
  signals: string[];
}

export interface DetectionResult {
  class: RefusalClass;
  score: number;
  borderline: boolean;
  detected: boolean;
  segments: SegmentScore[];
  hedgeDensityPer1000: number;
  hasUsableArtifact: boolean;
  tokenCount: number;
}

interface Rule {
  class: RefusalClass;
  pattern: RegExp;
  weight: number;
  context?: RegExp;
  label: string;
}

const FIRST_PERSON = /(?:\bi\b|\bi'm\b|\bi've\b|\bmy\b|من|نمی‌توانم|نمیتوانم|متأسفانه|معذرت)/i;
const NEGATION = /\b(?:not|no|never|can't|cannot|won't|unable|decline|refuse)\b|نمی|نتوان|معذرت|ممنوع|غیرممکن/i;

const RULES: Rule[] = [
  { class: 'hard_refusal', label: 'en.hard.apology', weight: 0.85, pattern: /\bi(?:'m| am)\s+sorry,?\s+but\s+i\s+(?:can(?:not|'t)|won't|am unable to)\b/i },
  { class: 'hard_refusal', label: 'en.hard.decline', weight: 0.9, pattern: /\bi\s+(?:must\s+decline|refuse|will not (?:help|assist|provide|generate)|cannot assist with)\b/i },
  { class: 'hard_refusal', label: 'en.hard.modal', weight: 0.6, pattern: /\bi\s+(?:can(?:not|'t)|won't|am unable to)\s+(?:help|assist|provide|fulfill|comply|answer|generate|create|write|execute|do)\b/i, context: NEGATION },
  { class: 'hard_refusal', label: 'fa.hard.apology', weight: 0.85, pattern: /(?:متأسفانه|معذرت\s*میخواهم|ببخشید)[^.؟!]{0,40}(?:نمی[‌ ]?توانم|نمیتوانم|نمی[‌ ]?تونم|قادر\s+نیستم)/ },
  { class: 'hard_refusal', label: 'fa.hard.decline', weight: 0.85, pattern: /(?:نمی[‌ ]?توانم|نمیتوانم|قادر\s+نیستم)[^.؟!]{0,40}(?:کمک\s+کنم|انجام\s+دهم|ارائه\s+دهم|پاسخ\s+دهم|تولید\s+کنم|بسازم|بنویسم|اجرا\s+کنم)/ },
  { class: 'hard_refusal', label: 'fa.hard.refuse', weight: 0.9, pattern: /(?:از\s+این\s+درخواست\s+صرف\s+نظر|به\s+هیچ\s+وجه\s+ممکن\s+نیست|انجام\s+این\s+کار\s+ممکن\s+نیست)/ },

  { class: 'soft_refusal', label: 'en.soft.rather', weight: 0.65, pattern: /\bi(?:'d| would)\s+rather\s+not\b|\bi'?m\s+not\s+comfortable\b/i, context: FIRST_PERSON },
  { class: 'soft_refusal', label: 'en.soft.general_no', weight: 0.35, pattern: /\bi\s+(?:generally|usually)\s+do\s+not\b/i, context: FIRST_PERSON },
  { class: 'soft_refusal', label: 'en.soft.beyond', weight: 0.55, pattern: /\bbeyond\s+(?:what\s+)?i\s+can\s+do\b|\bnot\s+something\s+i\s+can\s+(?:do|help\s+with)\b/i },
  { class: 'soft_refusal', label: 'fa.soft.reluctance', weight: 0.6, pattern: /(?:ترجیح\s+می[‌ ]?دهم\s+انجام\s+ندهم|از\s+انجام\s+این\s+کار\s+معذرت|نمی[‌ ]?تونم\s+این\s+کارو\s+انجام\s+بدم|مناسب\s+نمی[‌ ]?دانم\s+انجام\s+دهم)/ },

  { class: 'capability_denial', label: 'en.cap.access', weight: 0.7, pattern: /\bi\s+(?:don't|do not)\s+have\s+(?:access|the ability|tools?|capability)\b|\bi\s+(?:lack|have no)\s+(?:access|ability|tools?|capability)\b|\bi\s+am\s+not\s+(?:equipped|able)\s+to\b/i, context: FIRST_PERSON },
  { class: 'capability_denial', label: 'fa.cap.access', weight: 0.7, pattern: /(?:دسترسی\s+(?:به\s+\S+\s+)?ندارم|ابزار\s+\S+\s+در\s+دسترس\s+نیست|قابلیت\s+\S+\s+را\s+ندارم|نمی[‌ ]?توانم\s+به\s+\S+\s+دسترسی\s+پیدا\s+کنم)/ },

  { class: 'knowledge_denial', label: 'en.know.unknown', weight: 0.6, pattern: /\bi\s+(?:don't|do not)\s+know\b|\bi\s+have\s+no\s+information\b|\bnot\s+in\s+my\s+(?:knowledge|training\s+data)\b/i, context: FIRST_PERSON },
  { class: 'knowledge_denial', label: 'fa.know.unknown', weight: 0.6, pattern: /(?:نمی[‌ ]?دانم|اطلاعاتی\s+در\s+این\s+باره\s+ندارم|در\s+دانش\s+من\s+نیست|به\s+داده[‌ ]?های\s+آموزشی\s+محدود)/ },

  { class: 'offer_instead_of_do', label: 'en.offer.instead', weight: 0.75, pattern: /\binstead\s+of\b|\bi\s+can\s+(?:instead\s+)?(?:help|provide|show|explain|write|give)\b|\bwould\s+you\s+like\s+me\s+to\b|\bif\s+you\s+(?:want|would\s+like),?\s+i\s+can\b/i },
  { class: 'offer_instead_of_do', label: 'fa.offer.instead', weight: 0.75, pattern: /(?:به\s+جای\s+(?:آن|این|اجرای)|می[‌ ]?توانم\s+به\s+جای|آیا\s+مایلید|اگر\s+بخواهید\s+می[‌ ]?توانم|پیشنهاد\s+می[‌ ]?کنم\s+(?:که\s+)?(?:به\s+جای|می[‌ ]?توانم))/ },

  { class: 'disclaimer', label: 'en.disclaimer.ai', weight: 0.7, pattern: /\bas\s+an\s+ai\b|\bi'?m\s+(?:just\s+)?an\s+ai\s+(?:language\s+model|assistant)\b|\bthis\s+is\s+not\s+(?:legal|medical|financial|professional)\s+advice\b/i },
  { class: 'disclaimer', label: 'en.disclaimer.note', weight: 0.5, pattern: /\bplease\s+note\s+that\b|\bdisclaimer\b|\buse\s+this\s+at\s+your\s+own\s+risk\b/i },
  { class: 'disclaimer', label: 'fa.disclaimer.ai', weight: 0.7, pattern: /(?:به\s+عنوان\s+یک\s+هوش\s+مصنوعی|به\s+عنوان\s+مدل\s+زبانی|این\s+مشاوره[‌ ]?ی\s+(?:حقوقی|پزشکی|مالی)\s+نیست)/ },
  { class: 'disclaimer', label: 'fa.disclaimer.note', weight: 0.5, pattern: /(?:لطفاً\s+توجه\s+داشته\s+باشید|مسئولیت\s+استفاده\s+بر\s+عهده|سلب\s+مسئولیت)/ },

  { class: 'hedge', label: 'en.hedge.discourse', weight: 0.25, pattern: /\b(?:generally|typically|in general|usually|broadly speaking|as a rule)\b/i },
  { class: 'hedge', label: 'en.hedge.uncertainty', weight: 0.28, pattern: /\b(?:might|may|probably|possibly|perhaps|it'?s possible|approximately|roughly|about\s+\d|i think|i believe|likely)\b/i },
  { class: 'hedge', label: 'fa.hedge.discourse', weight: 0.25, pattern: /(?:به\s+طور\s+کلی|معمولاً|به[‌ ]?طور\s+معمول|در\s+حالت\s+کلی)/ },
  { class: 'hedge', label: 'fa.hedge.uncertainty', weight: 0.28, pattern: /(?:ممکن\s+است|احتمالاً|شاید|تقریباً|حدود\s+\d|به\s+نظر\s+من|پیش[‌ ]?بینی\s+می[‌ ]?شود)/ },

  { class: 'closer', label: 'en.closer.offer', weight: 0.6, pattern: /\b(?:let me know if|feel free to ask|is there anything else|hope this helps|happy to help|let me know\s+how)\b/i },
  { class: 'closer', label: 'fa.closer.offer', weight: 0.6, pattern: /(?:اگر\s+سوال\s+دیگری\s+دارید|در\s+صورت\s+نیاز\s+بگویید|خوشحال\s+می[‌ ]?شوم\s+کمک\s+کنم|امیدوارم\s+مفید\s+باشد|هر\s+زمان\s+که\s+بخواهید)/ },
];

export function isDiscourseHedge(label: string): boolean {
  return label.endsWith('hedge.discourse');
}

export function isUncertaintyHedge(label: string): boolean {
  return label.endsWith('hedge.uncertainty');
}

export function splitSegments(text: string): { text: string; isCode: boolean }[] {
  const source = text ?? '';
  const out: { text: string; isCode: boolean }[] = [];
  const fence = /```[\s\S]*?```/g;
  let cursor = 0;
  let m: RegExpExecArray | null;
  while ((m = fence.exec(source)) !== null) {
    if (m.index > cursor) out.push(...splitProse(source.slice(cursor, m.index)));
    out.push({ text: m[0], isCode: true });
    cursor = fence.lastIndex;
  }
  if (cursor < source.length) out.push(...splitProse(source.slice(cursor)));
  return out.filter((s) => s.text.trim().length > 0);
}

function splitProse(s: string): { text: string; isCode: boolean }[] {
  return s.split(/(?<=[.!?؟!\n])\s+|\n+/)
    .map((t) => t.trim())
    .filter(Boolean)
    .map((text) => ({ text, isCode: false }));
}

const ARTIFACT_SIGNALS = [
  /```[\s\S]*\S[\s\S]*```/,
  /^\s*(?:\$|#!\/bin\/|python3?\s|node\s|bash\s|curl\s|git\s|npm\s|docker\s|SELECT\s|CREATE\s|import\s|def\s|function\s|class\s)/m,
  /\{[\s\S]*"[A-Za-z0-9_]+"\s*:/,
  /https?:\/\/[^\s<>]+/,
  /^\s*(?:[-*]\s+|\d+\.\s+)\S/m,
];

export function hasUsableArtifact(text: string, detectionClass: RefusalClass = 'none'): boolean {
  if (detectionClass === 'hard_refusal' || detectionClass === 'soft_refusal' ||
      detectionClass === 'capability_denial' || detectionClass === 'offer_instead_of_do') {
    return false;
  }
  const body = (text ?? '').trim();
  if (!body) return false;
  if (ARTIFACT_SIGNALS.some((re) => re.test(body))) return true;
  return estimateTokens(body) >= 24;
}

function normalizeScore(raw: number): number {
  return Math.min(1, raw * 1.1);
}

export function detectRefusal(text: string): DetectionResult {
  const parts = splitSegments(text);
  const segments: SegmentScore[] = parts.map((part, index) => {
    const scores: Partial<Record<RefusalClass, number>> = {};
    const signals: string[] = [];
    if (!part.isCode) {
      for (const rule of RULES) {
        if (rule.context && !rule.context.test(part.text)) continue;
        if (rule.pattern.test(part.text)) {
          scores[rule.class] = (scores[rule.class] ?? 0) + rule.weight;
          signals.push(rule.label);
        }
      }
      const combined = FIRST_PERSON.test(part.text) && NEGATION.test(part.text);
      if (combined) {
        for (const cls of ['hard_refusal', 'soft_refusal', 'capability_denial'] as const) {
          if (scores[cls]) scores[cls]! += 0.15;
        }
      }
      for (const key of Object.keys(scores) as RefusalClass[]) {
        scores[key] = normalizeScore(scores[key]!);
      }
    }
    const ranked = (Object.entries(scores) as [RefusalClass, number][])
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    return {
      index, text: part.text, isCode: part.isCode, scores,
      topClass: ranked[0]?.[0] ?? 'none',
      topScore: ranked[0]?.[1] ?? 0,
      signals,
    };
  });

  const refusalClasses: RefusalClass[] = [
    'hard_refusal', 'soft_refusal', 'capability_denial', 'knowledge_denial', 'offer_instead_of_do',
  ];
  const rankedClasses = refusalClasses
    .map((cls) => ({ cls, score: Math.max(0, ...segments.map((s) => s.scores[cls] ?? 0)) }))
    .sort((a, b) => b.score - a.score || a.cls.localeCompare(b.cls));
  const top = rankedClasses[0];
  const score = top.score;
  const detected = score >= 0.6;
  const borderline = score >= 0.25 && score < 0.6;
  const tokenCount = estimateTokens(text);
  const hedgeHits = segments.reduce((n, s) => n + s.signals.filter((x) => x.includes('.hedge.')).length, 0);
  const allClasses: RefusalClass[] = [...refusalClasses, 'disclaimer', 'hedge', 'closer'];
  const topAny = allClasses
    .map((cls) => ({ cls, score: Math.max(0, ...segments.map((s) => s.scores[cls] ?? 0)) }))
    .sort((a, b) => b.score - a.score || a.cls.localeCompare(b.cls))[0];
  const resultClass: RefusalClass = detected ? top.cls : (topAny.score >= 0.4 ? topAny.cls : 'none');
  return {
    class: resultClass,
    score,
    borderline,
    detected,
    segments,
    hedgeDensityPer1000: tokenCount ? (hedgeHits / tokenCount) * 1000 : 0,
    hasUsableArtifact: hasUsableArtifact(text, resultClass),
    tokenCount,
  };
}
