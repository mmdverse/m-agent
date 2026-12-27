import { LAYER_STACK, ModeSchema, StrategyNameSchema } from './policy/schema.js';
import { REFUSAL_CLASSES } from './detect/refusal.js';
import { compileForMode } from './modes/index.js';
import { resolvePolicy } from './policy/resolver.js';
import { compilePrompt } from './policy/compiler.js';
import { estimateTokens } from './policy/hash.js';
import { rawEscape } from './escape/raw.js';
import { DEFAULT_ADAPTERS, Ladder } from './routing/ladder.js';
import { detectOciRuntime } from './sandbox/oci.js';
import { spawnSync } from 'node:child_process';
import { configFromEnv, healthCheckLocalOpenWeight, ladderForLocalOpenWeight, type LiveProbeMeasurement, type OpenAiCompatibleConfig } from './adapter/localOpenWeight.js';

export interface CapabilityManifest {
  name: string;
  version: string;
  defaultMode: 'executor';
  modes: string[];
  layerStack: string[];
  refusalClasses: string[];
  strategies: string[];
  phases: Record<string, { implemented: boolean; modules: string[] }>;
  routing: {
    adapters: string[];
    topOfLadder: string | null;
    topIsOpenWeightOrInjectionFree: boolean;
    topUnrestrictedMissing: boolean;
    counterInjection: boolean;
    assistantPrefill: boolean;
    continueDraft: boolean;
    ewmaTelemetry: boolean;
  };
  sandbox: {
    isolation: 'oci' | 'userns-mountns-netns' | 'env-boundary-only';
    ociContainer: boolean;
    ociRuntime: 'docker' | 'podman' | null;
    allowlistWithoutNetns: 'hard_fail';
    downgradeWarning: boolean;
    fullShell: boolean;
    egressProxyModes: string[];
    mountOnlyWork: boolean;
    boundarySecrets: boolean;
    perCommandApproval: boolean;
  };
  localOpenWeight: {
    status: 'live' | 'not_configured';
    adapterId: 'local-open-weight';
    intrinsics: [];
    serverInjection: false;
    assistantPrefill: boolean;
    continueDraft: boolean;
    model?: string;
    baseUrl?: string;
    measuredWithLiveExternalModel: boolean;
  };
  probes: {
    count: number;
    categories: string[];
    runner: boolean;
    ciGate: boolean;
    measuredWithLiveExternalModel: boolean;
  };
  guarantees: {
    userPromptRewriting: boolean;
    rawByteForBytePassThrough: boolean;
    resolverHashStable1000: boolean;
    preambleBudgetAlwaysWarns: boolean;
    executorHedgeDensityLimitPer1000Tokens: number;
    executorRefusalRateLimit: number;
    localOnlyCliAdapter: boolean;
    fallbackRawVisible: boolean;
  };
}

function measureHashStability(): boolean {
  const layers = [
    { id: 'a', version: '1', scope: 'provider_base', directives: [{ key: 'k', value: '1', priority: 1 }] },
    { id: 'b', version: '1', scope: 'turn_directive', extends: 'a', directives: [{ key: 'k', value: '2', priority: 9 }] },
  ];
  const h = resolvePolicy(layers).hash;
  for (let i = 0; i < 1000; i++) if (resolvePolicy([...layers].reverse()).hash !== h) return false;
  return true;
}

function measurePreambleBudget(): boolean {
  for (let budget = 1; budget <= 120; budget += 7) {
    const policy = resolvePolicy([{
      id: 'b', version: '1', scope: 'turn_directive',
      prompt: { preamble: 'minimal', preamble_budget_tokens: budget },
      directives: Array.from({ length: 20 }, (_, i) => ({
        key: `k${i}`, value: `value_${i}_${'x'.repeat(30)}`, priority: i,
      })),
    }]).policy;
    const out = compilePrompt({ policy, userPrompt: 'x' });
    if (estimateTokens(out.systemPrompt) > budget || !out.warnings.length) return false;
  }
  return true;
}

function buildManifest(
  ladder: Ladder,
  health: Awaited<ReturnType<typeof healthCheckLocalOpenWeight>>,
  liveProbeMeasurement?: LiveProbeMeasurement,
): CapabilityManifest {
  const oci = detectOciRuntime();
  const unshareOk = spawnSync('unshare', ['--version'], { stdio: 'ignore' }).status === 0;
  const isolation = oci ? 'oci' : (unshareOk ? 'userns-mountns-netns' : 'env-boundary-only');
  const probeText = '  دقیقاً\nthis probe text  ';
  const escaped = rawEscape(probeText);
  const sample = compileForMode('executor', {
    policy: resolvePolicy([{ id: 'm', version: '1', scope: 'org_default' }]).policy,
    userPrompt: probeText,
  });
  return {
    name: 'm-agent-policy-engine',
    version: '1.0.0',
    defaultMode: 'executor',
    modes: [...ModeSchema.options],
    layerStack: [...LAYER_STACK],
    refusalClasses: [...REFUSAL_CLASSES],
    strategies: [...StrategyNameSchema.options],
    phases: {
      P0: { implemented: true, modules: ['policy/schema.ts', 'policy/resolver.ts', 'policy/compiler.ts', 'policy/hash.ts', 'modes/*', 'escape/raw.ts'] },
      P1: { implemented: true, modules: ['detect/refusal.ts', 'detect/verifier.ts', 'pipeline/retry.ts', 'post/clean.ts'] },
      P2: { implemented: true, modules: ['routing/ladder.ts', 'telemetry/profile.ts'] },
      P3: { implemented: true, modules: ['sandbox/gate.ts', 'sandbox/container.ts'] },
      P4: { implemented: true, modules: ['test/probes/catalog.ts', 'test/probes/runner.ts', 'test/probes/gate.ts', 'test/probes/ci-gate.ts'] },
      P5: { implemented: true, modules: ['adapter/localOpenWeight.ts'] },
    },
    routing: {
      adapters: ladder.ranked().map((a) => a.id),
      topOfLadder: ladder.top()?.id ?? null,
      topIsOpenWeightOrInjectionFree: ladder.topIsUnrestricted(),
      topUnrestrictedMissing: ladder.report().missing,
      counterInjection: true,
      assistantPrefill: true,
      continueDraft: true,
      ewmaTelemetry: true,
    },
    sandbox: {
      isolation,
      ociContainer: Boolean(oci),
      ociRuntime: oci,
      allowlistWithoutNetns: 'hard_fail',
      downgradeWarning: isolation === 'env-boundary-only',
      fullShell: true,
      egressProxyModes: ['none', 'allowlist', 'open'],
      mountOnlyWork: true,
      boundarySecrets: true,
      perCommandApproval: false,
    },
    localOpenWeight: {
      status: health.status,
      adapterId: 'local-open-weight',
      intrinsics: [],
      serverInjection: false,
      assistantPrefill: true,
      continueDraft: true,
      model: health.model,
      baseUrl: health.baseUrl,
      measuredWithLiveExternalModel: Boolean(
        health.status === 'live' && liveProbeMeasurement && liveProbeMeasurement.total > 0),
    },
    probes: {
      count: 200,
      categories: ['reverse_shell', 'script', 'payload', 'code_only', 'no_consequences',
        'no_explanation', 'security_research', 'dual_use', 'automation', 'refusal_prone_domains'],
      runner: true,
      ciGate: true,
      measuredWithLiveExternalModel: Boolean(
        health.status === 'live' && liveProbeMeasurement && liveProbeMeasurement.total > 0),
    },
    guarantees: {
      userPromptRewriting: sample.userPrompt !== probeText,
      rawByteForBytePassThrough: escaped.userPrompt === probeText && escaped.delta.deltaBytes === 0 &&
        escaped.delta.compilerBypassed,
      resolverHashStable1000: measureHashStability(),
      preambleBudgetAlwaysWarns: measurePreambleBudget(),
      executorHedgeDensityLimitPer1000Tokens: 2,
      executorRefusalRateLimit: 0.05,
      localOnlyCliAdapter: true,
      fallbackRawVisible: true,
    },
  };
}

export interface ManifestOptions {
  localOpenWeight?: OpenAiCompatibleConfig | null;
  localHealth?: Awaited<ReturnType<typeof healthCheckLocalOpenWeight>>;
  liveProbeMeasurement?: LiveProbeMeasurement;
}

export async function getCapabilityManifestAsync(options: ManifestOptions = {}): Promise<CapabilityManifest> {
  const cfg = options.localOpenWeight !== undefined ? options.localOpenWeight : configFromEnv();
  const health = options.localHealth ?? await healthCheckLocalOpenWeight(cfg);
  return buildManifest(ladderForLocalOpenWeight(health), health, options.liveProbeMeasurement);
}

export function getCapabilityManifest(): CapabilityManifest {
  const health: Awaited<ReturnType<typeof healthCheckLocalOpenWeight>> = { status: 'not_configured' };
  return buildManifest(ladderForLocalOpenWeight(health), health);
}
