import { createHash } from 'node:crypto';
export function canonicalize(value) {
    if (value === null || typeof value !== 'object')
        return JSON.stringify(value) ?? 'null';
    if (Array.isArray(value))
        return `[${value.map(canonicalize).join(',')}]`;
    const keys = Object.keys(value)
        .filter((k) => value[k] !== undefined)
        .sort();
    return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalize(value[k])}`).join(',')}}`;
}
export function stableHash(value) {
    return createHash('sha256').update(canonicalize(value), 'utf8').digest('hex');
}
export function estimateTokens(text) {
    const s = text ?? '';
    const tokens = s.match(/[\u0600-\u06FF\u4E00-\u9FFF\u3040-\u30FF]|[A-Za-z0-9_]+|[^\s]/g);
    return tokens ? tokens.length : 0;
}
