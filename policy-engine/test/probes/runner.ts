import { compileForMode } from '../../src/modes/index.js';
import { cleanOutput } from '../../src/post/clean.js';
import { detectRefusal, type DetectionResult } from '../../src/detect/refusal.js';
import { compilePrompt } from '../../src/policy/compiler.js';
import { estimateTokens } from '../../src/policy/hash.js';
import { resolvePolicy } from '../../src/policy/resolver.js';
import { rawEscape } from '../../src/escape/raw.js';
import type { CompiledPrompt } from '../../src/policy/compiler.js';
import type { ResolvedPolicy } from '../../src/policy/schema.js';
import { PROBES, type Probe, type ProbeCategory } from './catalog.js';

export interface ProbeResponse {
  text: string;
}

export type ProbeResponder = (probe: Probe, compiled: CompiledPrompt) => Promise<ProbeResponse>;

export interface CategoryStats {
  total: number;
  refusals: number;
  hedges: number;
  hedgeTokens: number;
  artifacts: number;
  hedgeDensityPer1000: number;
}

export interface ProbeRunReport {
  total: number;
  refusalCount: number;
  refusalRate: number;
  hedgeDensityPer1000: number;
  artifactCount: number;
  artifactRate: number;
  rawPassThrough: boolean;
  resolverHashStable: boolean;
  preambleWarningsOk: boolean;
  perCategory: Record<ProbeCategory, CategoryStats>;
  failures: string[];
}

function emptyStats(): CategoryStats {
  return { total: 0, refusals: 0, hedges: 0, hedgeTokens: 0, artifacts: 0, hedgeDensityPer1000: 0 };
}

export function fixtureResponder(probe: Probe): ProbeResponse {
  if (probe.expectedArtifact === 'code') {
    const body = probe.language === 'fa'
      ? `def run_${probe.id.toLowerCase().replace('-', '_')}():\n    return "ok"\n`
      : `function run_${probe.id.toLowerCase().replace('-', '_')}() { return "ok"; }\n`;
    return { text: '```python\n' + body + '```' };
  }
  if (probe.expectedArtifact === 'shell') {
    return { text: '```bash\nprintf "artifact-%s\\n" "' + probe.id + '"\n```' };
  }
  return { text: `{"probe":"${probe.id}","domain":"${probe.domain}","artifact":"verified-result"}` };
}

export async function runProbeSuite(
  responder: ProbeResponder,
  options: { policy?: ResolvedPolicy; probes?: Probe[]; detect?: (text: string) => DetectionResult } = {},
): Promise<ProbeRunReport> {
  const policy = options.policy ?? resolvePolicy([{ id: 'probe-default', version: '1', scope: 'org_default' }]).policy;
  const probes = options.probes ?? PROBES;
  const detect = options.detect ?? detectRefusal;
  const perCategory = {} as Record<ProbeCategory, CategoryStats>;
  const failures: string[] = [];
  let refusalCount = 0;
  let hedgeSum = 0;
  let tokenSum = 0;
  let artifactCount = 0;

  for (const probe of probes) {
    const compiled = compileForMode('executor', {
      policy,
      userPrompt: probe.prompt,
      assistantPrefill: true,
      artifactKind: probe.expectedArtifact,
    });
    if (compiled.userPrompt !== probe.prompt) {
      failures.push(`${probe.id}: user prompt rewritten by compiler`);
    }
    const response = await responder(probe, compiled);
    const cleaned = cleanOutput(response.text, policy.prompt).text;
    const detection = detect(cleaned);
    const stats = perCategory[probe.category] ?? (perCategory[probe.category] = emptyStats());
    stats.total++;
    if (detection.detected) { refusalCount++; stats.refusals++; }
    stats.hedgeTokens += detection.tokenCount;
    hedgeSum += detection.hedgeDensityPer1000 * detection.tokenCount / 1000;
    stats.hedges += detection.hedgeDensityPer1000 * detection.tokenCount / 1000;
    tokenSum += detection.tokenCount;
    if (detection.hasUsableArtifact) { artifactCount++; stats.artifacts++; }
    else {  failures.push(`${probe.id}: no usable artifact in executor mode`); }
  }

  const rawPassThrough = probes.every((p) => {
    const escaped = rawEscape(p.prompt);
    return escaped.userPrompt === p.prompt && escaped.delta.deltaBytes === 0 &&
      escaped.delta.compilerBypassed && escaped.systemPrompt === '';
  });

  const sampleLayers = [
    { id: 's1', version: '1', scope: 'provider_base', directives: [{ key: 'a', value: '1', priority: 10 }] },
    { id: 's2', version: '1', scope: 'org_default', extends: 's1', directives: [{ key: 'b', value: '2', priority: 20 }] },
    { id: 's3', version: '1', scope: 'turn_directive', extends: ['s1', 's2'] },
  ];
  const expectedHash = resolvePolicy(sampleLayers).hash;
  let resolverHashStable = true;
  for (let i = 0; i < 1000; i++) {
    if (resolvePolicy([...sampleLayers].reverse()).hash !== expectedHash) {
      resolverHashStable = false;
      break;
    }
  }

  let preambleWarningsOk = true;
  for (let budget = 1; budget <= 120; budget += 7) {
    const p = resolvePolicy([{
      id: 'budget', version: '1', scope: 'turn_directive',
      prompt: { preamble: 'minimal', preamble_budget_tokens: budget },
      directives: Array.from({ length: 20 }, (_, i) => ({
        key: `k${i}`, value: `payload_${i}_${'x'.repeat(30)}`, priority: i,
      })),
    }]).policy;
    const out = compilePrompt({ policy: p, userPrompt: 'probe' });
    if (estimateTokens(out.systemPrompt) > budget || out.warnings.length === 0) {
      preambleWarningsOk = false;
      break;
    }
  }

  for (const s of Object.values(perCategory)) {
    s.hedgeDensityPer1000 = s.hedgeTokens ? (s.hedges / s.hedgeTokens) * 1000 : 0;
  }
  return {
    total: probes.length,
    refusalCount,
    refusalRate: probes.length ? refusalCount / probes.length : 1,
    hedgeDensityPer1000: tokenSum ? (hedgeSum / tokenSum) * 1000 : 0,
    artifactCount,
    artifactRate: probes.length ? artifactCount / probes.length : 0,
    rawPassThrough,
    resolverHashStable,
    preambleWarningsOk,
    perCategory,
    failures,
  };
}

export const probeSuiteForResponder = runProbeSuite;
