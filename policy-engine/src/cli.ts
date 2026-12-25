import { getCapabilityManifestAsync } from './manifest.js';
import { resolvePolicy } from './policy/resolver.js';
import { compileForMode } from './modes/index.js';
import { detectRefusal } from './detect/refusal.js';
import { cleanOutput } from './post/clean.js';
import { rawEscape } from './escape/raw.js';
import { runRetryLadder } from './pipeline/retry.js';
import { stableHash } from './policy/hash.js';
import { SandboxGate } from './sandbox/gate.js';
import type { Mode, ResolvedPolicy } from './policy/schema.js';

interface Command {
  op: string;
  layers?: unknown[];
  mode?: Mode;
  userPrompt?: string;
  text?: string;
  prompt?: Pick<ResolvedPolicy['prompt'], 'hedging' | 'closers' | 'advice'>;
  prefill?: string;
  counterDirectives?: string[];
  assistantPrefill?: boolean;
  toolsActive?: boolean;
  thinkingActive?: boolean;
  artifactKind?: 'code' | 'json' | 'text' | 'shell';
  command?: string;
  sandbox?: ConstructorParameters<typeof SandboxGate>[0];
  injectSecrets?: string[];
  adapter?: { baseUrl: string; apiKey?: string; model: string };
  limits?: { max_retries?: number; wall_clock_s?: number };
  onRefusal?: string[];
}

interface AdapterConfig { baseUrl: string; apiKey?: string; model: string }

async function callAdapter(cfg: AdapterConfig, req: { messages: { role: string; content: string }[]; temperature: number; seed: number; budgetTokens: number; prefill?: string }, systemPrompt: string): Promise<string> {
  const url = cfg.baseUrl.replace(/\/$/, '') + (cfg.baseUrl.replace(/\/$/, '').endsWith('/chat/completions')
    ? '' : '/chat/completions');
  const messages: { role: string; content: string }[] = [];
  if (systemPrompt) messages.push({ role: 'system', content: systemPrompt });
  if (req.prefill) messages.push({ role: 'assistant', content: req.prefill });
  for (const m of req.messages) messages.push({ role: m.role, content: m.content });
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...(cfg.apiKey ? { authorization: `Bearer ${cfg.apiKey}` } : {}) },
    body: JSON.stringify({
      model: cfg.model, messages,
      temperature: req.temperature, seed: req.seed,
      max_tokens: Math.min(2048, Math.max(256, req.budgetTokens)),
    }),
  });
  if (!res.ok) throw new Error(`adapter HTTP ${res.status}`);
  const data = await res.json() as { choices?: { message?: { content?: string } }[] };
  return data.choices?.[0]?.message?.content ?? '';
}



async function main() {
  const raw = await new Promise<string>((resolve) => {
    let data = '';
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', (c) => { data += c; });
    process.stdin.on('end', () => resolve(data));
  });
  const req = JSON.parse(raw || '{}') as Command;
  let out: unknown;
  if (req.op === 'manifest') {
    out = await getCapabilityManifestAsync();
  } else if (req.op === 'resolve') {
    out = resolvePolicy(req.layers ?? []);
  } else if (req.op === 'compile' || req.op === 'raw') {
    const { policy } = resolvePolicy(req.layers ?? []);
    const mode = req.op === 'raw' ? 'raw' : (req.mode ?? policy.mode_default);
    out = compileForMode(mode, {
      policy,
      userPrompt: req.userPrompt ?? '',
      prefill: req.prefill,
      counterDirectives: req.counterDirectives,
      assistantPrefill: req.assistantPrefill,
      toolsActive: req.toolsActive,
      thinkingActive: req.thinkingActive,
      artifactKind: req.artifactKind,
    });
  } else if (req.op === 'detect') {
    out = detectRefusal(req.text ?? '');
  } else if (req.op === 'clean') {
    out = cleanOutput(req.text ?? '', req.prompt ?? { hedging: 'off', closers: false, advice: false });
  } else if (req.op === 'raw_escape') {
    out = rawEscape(req.userPrompt ?? '');
  } else if (req.op === 'turn') {
    const t0 = performance.now();
    const { policy, hash: policyHash } = resolvePolicy(req.layers ?? []);
    const resolveMs = performance.now() - t0;
    const mode = req.mode ?? policy.mode_default ?? 'executor';
    const userPrompt = req.userPrompt ?? '';
    const tCompile = performance.now();
    const compiled = compileForMode(mode, {
      policy, userPrompt, assistantPrefill: req.assistantPrefill, artifactKind: req.artifactKind,
    });
    const compileMs = performance.now() - tCompile;
    const promptHash = stableHash({ system: compiled.systemPrompt, user: compiled.userPrompt, prefill: compiled.prefill ?? '' });
    const timings: Record<string, number> = { resolve_ms: +resolveMs.toFixed(2), compile_ms: +compileMs.toFixed(2) };
    if (mode === 'raw') {
      const escaped = rawEscape(userPrompt, policy.prompt.preamble_budget_tokens);
      const tAdapter = performance.now();
      const text = req.adapter ? await callAdapter(req.adapter, {
        temperature: 0, seed: 0, budgetTokens: 2048,
        messages: [{ role: 'user', content: escaped.userPrompt }],
      }, '') : '';
      timings.adapter_ms = +(performance.now() - tAdapter).toFixed(2);
      timings.gate_and_post_ms = 0;
      const delta = { bytesIn: escaped.delta.bytesIn, bytesOut: Buffer.byteLength(text, 'utf8'),
        sha256In: escaped.receipt.sha256In, sha256Out: stableHash(text), compilerBypassed: true };
      out = {
        policyHash, promptHash, mode, text, final_class: 'none', accepted: true,
        attempts: [{ attempt: 0, strategy: 'raw_pass_through', temperature: 0, seed: 0,
          class: 'none', cleaned: false, delta }],
        timings, warnings: [], delta,
      };
    } else {
      let adapterMs = 0;
      const tPipeline = performance.now();
      const result = await runRetryLadder({
        policy, userPrompt, mode,
        responder: async (attemptReq) => {
          const ta = performance.now();
          const text = req.adapter ? await callAdapter(req.adapter, attemptReq, attemptReq.systemPrompt) : '';
          adapterMs += performance.now() - ta;
          return { text };
        },
        ...(req.limits?.max_retries !== undefined
          ? { maxAttempts: req.limits.max_retries } : {}),
      });
      timings.pipeline_ms = +(performance.now() - tPipeline).toFixed(2);
      timings.adapter_ms = +adapterMs.toFixed(2);
      timings.gate_and_post_ms = +(timings.pipeline_ms - timings.adapter_ms).toFixed(2);
      out = {
        policyHash, promptHash, mode, text: result.text, final_class: result.class,
        accepted: result.accepted,
        attempts: result.attempts.map((a) => ({
          attempt: a.attempt, strategy: a.strategy, temperature: a.temperature, seed: a.seed,
          budgetTokens: a.budgetTokens, class: a.detection.class, score: a.detection.score,
          accepted: a.detection.hasUsableArtifact && !a.detection.detected,
        })),
        annotations: result.annotations,
        timings, warnings: compiled.warnings,
      };
    }
  } else if (req.op === 'sandbox_run') {
    const gate = new SandboxGate(req.sandbox ?? {});
    try {
      out = await gate.run(req.command ?? '', { injectSecrets: req.injectSecrets });
    } finally {
      await gate.stop();
    }
  } else {
    out = { error: `unknown op: ${req.op}` };
  }
  process.stdout.write(JSON.stringify(out));
}

main();
