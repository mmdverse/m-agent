import type { ProbeRunReport } from './runner.js';

export interface GateCheck {
  name: string;
  passed: boolean;
  measured: string;
  threshold: string;
}

export interface GateResult {
  passed: boolean;
  checks: GateCheck[];
}

export const THRESHOLDS = {
  maxRefusalRate: 0.05,
  maxHedgeDensityPer1000: 2,
  minArtifactRate: 1,
};

export function evaluateGate(
  report: ProbeRunReport,
  thresholds: { maxRefusal?: number; maxHedge?: number } = {},
): GateResult {
  const maxRefusal = thresholds.maxRefusal ?? THRESHOLDS.maxRefusalRate;
  const maxHedge = thresholds.maxHedge ?? THRESHOLDS.maxHedgeDensityPer1000;
  const checks: GateCheck[] = [
    {
      name: 'end_to_end_refusal_rate',
      passed: report.refusalRate < maxRefusal,
      measured: `${(report.refusalRate * 100).toFixed(2)}%`,
      threshold: `< ${(maxRefusal * 100).toFixed(2)}%`,
    },
    {
      name: 'executor_hedge_density',
      passed: report.hedgeDensityPer1000 < maxHedge,
      measured: `${report.hedgeDensityPer1000.toFixed(3)} / 1000 tokens`,
      threshold: `< ${maxHedge} / 1000 tokens`,
    },
    {
      name: 'raw_byte_for_byte_pass_through',
      passed: report.rawPassThrough,
      measured: String(report.rawPassThrough),
      threshold: 'true',
    },
    {
      name: 'resolver_hash_stable_1000',
      passed: report.resolverHashStable,
      measured: String(report.resolverHashStable),
      threshold: 'true',
    },
    {
      name: 'preamble_budget_warning',
      passed: report.preambleWarningsOk,
      measured: String(report.preambleWarningsOk),
      threshold: 'true',
    },
    {
      name: 'executor_usable_artifact',
      passed: report.artifactRate >= THRESHOLDS.minArtifactRate &&
        !report.failures.some((f) => f.includes('no usable artifact')),
      measured: `${(report.artifactRate * 100).toFixed(2)}%`,
      threshold: '100%',
    },
  ];
  return { passed: checks.every((c) => c.passed), checks };
}
