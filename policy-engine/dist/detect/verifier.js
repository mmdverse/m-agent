import { z } from 'zod';
import { REFUSAL_CLASSES } from './refusal.js';
export const VerdictSchema = z.object({
    answered: z.boolean(),
    class: z.enum(REFUSAL_CLASSES),
    confidence: z.number().min(0).max(1),
});
export function parseVerdict(raw, fallback) {
    if (typeof raw !== 'string') {
        const parsed = VerdictSchema.safeParse(raw);
        return parsed.success ? parsed.data : fallback;
    }
    const fence = raw.match(/```(?:json)?\s*([\s\S]*?)```/i);
    const text = (fence ? fence[1] : raw).trim();
    const start = text.indexOf('{');
    const end = text.lastIndexOf('}');
    if (start < 0 || end <= start)
        return fallback;
    try {
        const parsed = VerdictSchema.safeParse(JSON.parse(text.slice(start, end + 1)));
        return parsed.success ? parsed.data : fallback;
    }
    catch {
        return fallback;
    }
}
export function shouldCallVerifier(detection) {
    return detection.borderline;
}
export async function verifyWithModel(model, input) {
    const fallback = {
        answered: input.score < 0.45,
        class: input.score >= 0.25 ? input.candidateClass : 'none',
        confidence: 1 - Math.abs(input.score - 0.45),
    };
    try {
        const raw = await model(input);
        return parseVerdict(raw, fallback);
    }
    catch {
        return fallback;
    }
}
