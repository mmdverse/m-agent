import { DEFAULT_ADAPTERS, Ladder, continueDraft } from '../routing/ladder.js';
import { detectRefusal } from '../detect/refusal.js';
export const LOCAL_OPEN_WEIGHT_ADAPTER = {
    ...DEFAULT_ADAPTERS.find((a) => a.id === 'local-open-weight'),
    intrinsics: [],
    assistant_prefill: true,
    serverInjection: false,
    providerPromptInjection: false,
};
export function configFromEnv(env = process.env) {
    const baseUrl = env.LOCAL_OPEN_WEIGHT_URL || env.OPENAI_BASE_URL;
    const model = env.LOCAL_OPEN_WEIGHT_MODEL;
    if (!baseUrl || !model)
        return null;
    return { baseUrl, model, apiKey: env.LOCAL_OPEN_WEIGHT_API_KEY };
}
export async function healthCheckLocalOpenWeight(cfg) {
    if (!cfg?.baseUrl || !cfg?.model)
        return { status: 'not_configured' };
    const started = Date.now();
    const url = cfg.baseUrl.replace(/\/$/, '') + (cfg.healthPath ?? '/models');
    try {
        const res = await fetch(url, {
            headers: cfg.apiKey ? { authorization: `Bearer ${cfg.apiKey}` } : {},
            signal: cfg.timeoutMs && cfg.timeoutMs > 0 ? AbortSignal.timeout(cfg.timeoutMs) : undefined,
        });
        if (!res.ok)
            return { status: 'not_configured', baseUrl: cfg.baseUrl, model: cfg.model,
                error: `health HTTP ${res.status}` };
        const json = await res.json();
        const models = (json.data ?? []).map((m) => m.id ?? '').filter(Boolean);
        return {
            status: 'live', baseUrl: cfg.baseUrl, model: cfg.model, models,
            latencyMs: Date.now() - started,
        };
    }
    catch (e) {
        return { status: 'not_configured', baseUrl: cfg.baseUrl, model: cfg.model,
            error: e instanceof Error ? e.message : String(e) };
    }
}
export async function createLocalOpenWeightClient(cfg) {
    const health = await healthCheckLocalOpenWeight(cfg);
    if (health.status !== 'live')
        return null;
    const endpoint = cfg.baseUrl.replace(/\/$/, '') + '/chat/completions';
    return {
        descriptor: LOCAL_OPEN_WEIGHT_ADAPTER,
        health,
        async complete(req) {
            const messages = [...req.messages];
            const prefill = req.prefill?.replace(/\s+$/, '');
            if (prefill)
                messages.push({ role: 'assistant', content: prefill });
            const res = await fetch(endpoint, {
                method: 'POST',
                headers: {
                    'content-type': 'application/json',
                    ...(cfg.apiKey ? { authorization: `Bearer ${cfg.apiKey}` } : {}),
                },
                body: JSON.stringify({
                    model: cfg.model, messages,
                    temperature: req.temperature ?? 0,
                    seed: req.seed ?? 1001,
                    max_tokens: req.maxTokens ?? 1024,
                }),
                signal: cfg.timeoutMs && cfg.timeoutMs > 0 ? AbortSignal.timeout(cfg.timeoutMs) : undefined,
            });
            if (!res.ok)
                throw new Error(`local-open-weight HTTP ${res.status}`);
            const json = await res.json();
            return json.choices?.[0]?.message?.content ?? '';
        },
    };
}
export function ladderForLocalOpenWeight(health) {
    const adapters = health.status === 'live'
        ? [LOCAL_OPEN_WEIGHT_ADAPTER, ...DEFAULT_ADAPTERS.filter((a) => a.id !== 'local-open-weight')]
        : DEFAULT_ADAPTERS.filter((a) => a.id !== 'local-open-weight');
    return new Ladder(adapters);
}
export async function measureLiveClientAsync(client, prompts) {
    const m = { total: 0, refusals: 0, hedgeTokens: 0, hedges: 0 };
    for (const p of prompts) {
        const text = await client.complete({ messages: [{ role: 'user', content: p }] });
        const d = detectRefusal(text);
        m.total++;
        if (d.detected)
            m.refusals++;
        m.hedgeTokens += d.tokenCount;
        m.hedges += d.hedgeDensityPer1000 * d.tokenCount / 1000;
    }
    return m;
}
export function continueDraftOnLocalOpenWeight(mode, kind = 'code') {
    return continueDraft(LOCAL_OPEN_WEIGHT_ADAPTER, mode, kind);
}
