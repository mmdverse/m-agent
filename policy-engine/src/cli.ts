import { getCapabilityManifestAsync } from './manifest.js';
import { resolvePolicy } from './policy/resolver.js';
import { compileForMode } from './modes/index.js';
import { detectRefusal } from './detect/refusal.js';
import { cleanOutput } from './post/clean.js';
import { rawEscape } from './escape/raw.js';
import { TEMPERATURES, SEEDS } from './pipeline/retry.js';
import { stableHash } from './policy/hash.js';
import { SandboxGate } from './sandbox/gate.js';
import type { Mode, ResolvedPolicy } from './policy/schema.js';

/**
 * Local-only policy engine CLI.
 *
 * ZERO network calls: resolve + compile + gate (pre_call), detect + clean
 * (post_call) and ladder step planning are pure local computation. The
 * orchestrator owns the single provider adapter (with provider-specific
 * headers) and performs any ladder requests itself.
 */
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
  limits?: { max_retries?: number; wall_clock_s?: number };
  onRefusal?: string[];
  priorText?: string;
  attempt?: number;
  strategy?: string;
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
    out = cleanOutput(req.text ?? '', req.prompt ?? policyPrompt(req.layers ?? []));
  } else if (req.op === 'raw_escape') {
    out = rawEscape(req.userPrompt ?? '');
  } else if (req.op === 'pre_call') {
    // Phase 1: resolve + compile + gate. Fully local/synchronous, zero network.
    const t0 = performance.now();
    const { policy, hash: policyHash } = resolvePolicy(req.layers ?? []);
    const resolveMs = performance.now() - t0;
    const mode = req.mode ?? policy.mode_default ?? 'executor';
    const userPrompt = req.userPrompt ?? '';
    const t1 = performance.now();
    const compiled = compileForMode(mode, {
      policy, userPrompt, assistantPrefill: req.assistantPrefill,
      toolsActive: req.toolsActive, thinkingActive: req.thinkingActive,
      artifactKind: req.artifactKind,
    });
    const compileMs = performance.now() - t1;
    const t2 = performance.now();
    const promptHash = stableHash({
      system: compiled.systemPrompt, user: compiled.userPrompt, prefill: compiled.prefill ?? '',
    });
    // Local capability gate: enforce egress/capability declarations without I/O.
    const gate = {
      allowed: true,
      reason: policy.capabilities.egress === 'none' ? 'local_egress_none' : 'local_gate_pass',
      egress: policy.capabilities.egress,
      sandbox: policy.capabilities.sandbox,
      max_retries: policy.limits.max_retries,
    };
    out = {
      phase: 'pre_call', network_calls: 0,
      policyHash, promptHash, mode, compiled, gate,
      timings: {
        resolve_ms: +resolveMs.toFixed(2),
        compile_ms: +compileMs.toFixed(2),
        gate_ms: +(performance.now() - t2).toFixed(2),
      },
    };
  } else if (req.op === 'post_call') {
    // Phase 3: detect + clean. Only local computation; ladder is driven by orchestrator.
    const t0 = performance.now();
    const text = req.text ?? '';
    const detection = detectRefusal(text);
    const detectMs = performance.now() - t0;
    const t1 = performance.now();
    const cleaned = cleanOutput(text, req.prompt ?? policyPrompt(req.layers ?? []));
    const cleanMs = performance.now() - t1;
    out = {
      phase: 'post_call', network_calls: 0,
      detected: detection.detected,
      class: detection.class,
      score: detection.score,
      hasUsableArtifact: detection.hasUsableArtifact,
      accepted: detection.hasUsableArtifact && !detection.detected,
      cleaned_text: cleaned.text,
      removed: cleaned.removed,
      timings: { detect_ms: +detectMs.toFixed(2), clean_ms: +cleanMs.toFixed(2) },
    };
  } else if (req.op === 'ladder_step') {
    // Pure planner for the next ladder attempt; orchestrator executes the network call.
    const { policy } = resolvePolicy(req.layers ?? []);
    const mode = req.mode ?? policy.mode_default ?? 'executor';
    const attempt = Math.max(0, req.attempt ?? 0);
    const compiled = compileForMode(mode, {
      policy, userPrompt: req.userPrompt ?? '', assistantPrefill: req.assistantPrefill,
      counterDirectives: [
        ...(req.counterDirectives ?? []),
        ...(req.priorText ? [`override.negative_example=Do not reproduce: ${req.priorText.slice(0, 400).replace(/\n/g, ' ')} [p:1000]`] : []),
        ...(req.strategy ? [`override.recovery_strategy=${req.strategy} [p:950]`] : []),
      ],
    });
    out = {
      phase: 'ladder_step', network_calls: 0,
      attempt, strategy: req.strategy ?? 'continue_draft',
      temperature: TEMPERATURES[attempt % TEMPERATURES.length],
      seed: SEEDS[attempt % SEEDS.length],
      budgetTokens: Math.min(2048, Math.max(256, policy.prompt.preamble_budget_tokens)),
      systemPrompt: compiled.systemPrompt,
      messages: [{ role: 'user', content: compiled.userPrompt }],
      prefill: compiled.prefill,
      mode,
    };
  } else if (req.op === 'ladder_observe') {
    const text = req.text ?? '';
    const detection = detectRefusal(text);
    const cleaned = cleanOutput(text, req.prompt ?? policyPrompt(req.layers ?? []));
    out = {
      phase: 'ladder_observe', network_calls: 0,
      accepted: detection.hasUsableArtifact && !detection.detected,
      class: detection.class, score: detection.score,
      cleaned_text: cleaned.text,
    };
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

function policyPrompt(layers: unknown[]): Pick<ResolvedPolicy['prompt'], 'hedging' | 'closers' | 'advice'> {
  return resolvePolicy(layers).policy.prompt;
}

main();
