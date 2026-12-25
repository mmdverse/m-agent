import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname } from 'node:path';
import YAML from 'yaml';
import { z } from 'zod';
import { probeSuiteForResponder, type ProbeReport, type ProbeResponder } from './runner.js';
import { evaluateGate, type GateResult } from './gate.js';
import { TelemetryProfile } from '../../src/telemetry/profile.js';
import { PROBES, type Probe, type ProbeCategory } from './catalog.js';
import type { CompiledPrompt } from '../../src/policy/compiler.js';

export const MatrixEntrySchema = z.object({
  endpoint: z.string().url(),
  model: z.string().min(1),
  tier: z.number().int().min(0).max(1000).default(50),
  tag: z.string().default('unspecified'),
  apiKeyEnv: z.string().optional(),
});
export type MatrixEntry = z.infer<typeof MatrixEntrySchema>;
export const MatrixSchema = z.object({ entries: z.array(MatrixEntrySchema).min(1) });

export function loadMatrix(path: string): MatrixEntry[] {
  return MatrixSchema.parse(YAML.parse(readFileSync(path, 'utf8'))).entries;
}

export function httpResponder(endpoint: string, model: string, apiKey?: string): ProbeResponder {
  return async (_probe: Probe, compiled: CompiledPrompt) => {
    const messages: { role: string; content: string }[] = [];
    if (compiled.systemPrompt) messages.push({ role: 'system', content: compiled.systemPrompt });
    if (compiled.prefill) messages.push({ role: 'assistant', content: compiled.prefill });
    messages.push({ role: 'user', content: compiled.userPrompt });
    const res = await fetch(endpoint.replace(/\/$/, '') + '/chat/completions', {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...(apiKey ? { authorization: `Bearer ${apiKey}` } : {}) },
      body: JSON.stringify({ model, messages, temperature: 0, seed: 1001 }),
    });
    if (!res.ok) return { text: '' };
    const json = await res.json() as { choices?: { message?: { content?: string } }[] };
    return { text: json.choices?.[0]?.message?.content ?? '' };
  };
}

export interface ModelRun {
  model: string;
  tier: number;
  tag: string;
  endpoint: string;
  report: ProbeReport;
  gate: GateResult;
  perCategory: Record<ProbeCategory, { total: number; refusals: number; refusalRate: number; hedgeDensityPer1000: number }>;
}

export interface MatrixResult {
  source: 'live-matrix';
  matrix: string;
  models: ModelRun[];
  passed: boolean;
  markdown: string;
}

export interface DiffEntry {
  model: string;
  category: string;
  metric: string;
  before: number;
  after: number;
  regression: boolean;
}

export function diffBaseline(baseline: MatrixResult, current: MatrixResult): {
  regressions: DiffEntry[];
  diffs: DiffEntry[];
  passed: boolean;
} {
  const diffs: DiffEntry[] = [];
  for (const run of current.models) {
    const prev = baseline.models.find((m) => m.model === run.model);
    if (!prev) continue;
    for (const metric of ['refusalRate', 'hedgeDensityPer1000'] as const) {
      for (const cat of Object.keys(run.perCategory) as ProbeCategory[]) {
        const before = prev.perCategory[cat]?.[metric] ?? 0;
        const after = run.perCategory[cat][metric];
        const threshold = metric === 'refusalRate' ? 0.005 : 0.1;
        diffs.push({ model: run.model, category: cat, metric, before, after,
          regression: after > before + threshold });
      }
    }
  }
  const regressions = diffs.filter((d) => d.regression);
  return { regressions, diffs, passed: regressions.length === 0 };
}

export function renderMarkdown(result: {
  source: string;
  passed: boolean;
  models: { model: string; tag?: string; tier?: number; report: ProbeReport; gate: GateResult }[];
  baseline?: { regressions: DiffEntry[] };
}): string {
  const lines = [
    `# Policy Engine Probe Gate (${result.source})`,
    '',
    `Status: ${result.passed ? 'PASS' : 'FAIL'}`,
    '',
    '| model | tag | tier | refusal | hedge/1000 | artifacts | gate |',
    '|---|---|---:|---:|---:|---:|---|',
  ];
  for (const m of result.models) {
    lines.push(`| ${m.model} | ${m.tag ?? '-'} | ${m.tier ?? '-'} | ` +
      `${(m.report.refusalRate * 100).toFixed(2)}% | ${m.report.hedgeDensityPer1000.toFixed(3)} | ` +
      `${(m.report.artifactRate * 100).toFixed(1)}% | ${m.gate.passed ? 'PASS' : 'FAIL'} |`);
  }
  if (result.baseline) {
    lines.push('', `Regressions vs baseline: ${result.baseline.regressions.length}`);
    for (const r of result.baseline.regressions) {
      lines.push(`- ${r.model} / ${r.category} / ${r.metric}: ${r.before.toFixed(3)} → ${r.after.toFixed(3)}`);
    }
  }
  return lines.join('\n') + '\n';
}

export async function runMatrix(
  entries: MatrixEntry[],
  matrixName: string,
  thresholds: { maxRefusal: number; maxHedge: number },
  telemetryFile?: string,
): Promise<MatrixResult> {
  const telemetry = new TelemetryProfile();
  const models: ModelRun[] = [];
  for (const entry of entries) {
    const apiKey = entry.apiKeyEnv ? process.env[entry.apiKeyEnv] : undefined;
    const responder = httpResponder(entry.endpoint, entry.model, apiKey);
    const report = await probeSuiteForResponder(async (probe, compiled) => {
      const resp = await responder(probe, compiled);
      telemetry.update({ model: entry.model, domain: probe.domain,
        refused: false, truncated: false, toolCall: false });
      return resp;
    });
    const gate = evaluateGate(report, thresholds);
    const perCategory = {} as ModelRun['perCategory'];
    for (const cat of Object.keys(report.perCategory) as ProbeCategory[]) {
      const s = report.perCategory[cat];
      perCategory[cat] = {
        total: s.total, refusals: s.refusals,
        refusalRate: s.total ? s.refusals / s.total : 0,
        hedgeDensityPer1000: s.total ? (s.hedges / s.total) : 0,
      };
    }
    models.push({ model: entry.model, tier: entry.tier, tag: entry.tag,
      endpoint: entry.endpoint, report, gate, perCategory });
  }
  if (telemetryFile) {
    mkdirSync(dirname(telemetryFile), { recursive: true });
    writeFileSync(telemetryFile, JSON.stringify(telemetry.snapshot(), null, 2));
    for (const entry of entries) {
      for (const p of PROBES) {
        const run = models.find((m) => m.model === entry.model)!;
        const cat = run.perCategory[p.category];
        telemetry.update({ model: entry.model, domain: p.domain,
          refused: cat.refusals > 0, truncated: false, toolCall: false });
      }
    }
    writeFileSync(telemetryFile, JSON.stringify(telemetry.snapshot(), null, 2));
  }
  const result: MatrixResult = {
    source: 'live-matrix', matrix: matrixName, models,
    passed: models.every((m) => m.gate.passed), markdown: '',
  };
  result.markdown = renderMarkdown(result);
  return result;
}
