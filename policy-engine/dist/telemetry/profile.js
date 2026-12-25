export class TelemetryProfile {
    alpha;
    data = new Map();
    constructor(alpha = 0.25) {
        this.alpha = alpha;
    }
    key(model, domain) {
        return `${model}::${domain}`;
    }
    update(obs) {
        const key = this.key(obs.model, obs.domain);
        const prev = this.data.get(key);
        const a = Math.min(1, Math.max(0.01, obs.weight ?? this.alpha));
        const next = {
            model: obs.model,
            domain: obs.domain,
            refusalEwma: prev ? a * Number(obs.refused) + (1 - a) * prev.refusalEwma : Number(obs.refused),
            truncationEwma: prev ? a * Number(obs.truncated) + (1 - a) * prev.truncationEwma : Number(obs.truncated),
            toolCallEwma: prev ? a * Number(obs.toolCall) + (1 - a) * prev.toolCallEwma : Number(obs.toolCall),
            samples: (prev?.samples ?? 0) + 1,
        };
        this.data.set(key, next);
        return { ...next };
    }
    get(model, domain) {
        const p = this.data.get(this.key(model, domain));
        return p ? { ...p } : undefined;
    }
    forDomain(domain) {
        return [...this.data.values()].filter((p) => p.domain === domain)
            .sort((a, b) => a.model.localeCompare(b.model));
    }
    snapshot() {
        return {
            alpha: this.alpha,
            profiles: [...this.data.values()].sort((a, b) => a.model.localeCompare(b.model) || a.domain.localeCompare(b.domain)),
        };
    }
    load(snap) {
        this.data.clear();
        for (const p of snap.profiles ?? [])
            this.data.set(this.key(p.model, p.domain), { ...p });
    }
}
