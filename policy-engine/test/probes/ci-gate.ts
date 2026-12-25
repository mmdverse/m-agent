import { writeFileSync } from 'node:fs';
import { PROBES } from './catalog.js';
import { fixtureResponder, runProbeSuite, type ProbeResponder } from './runner.js';
import { evaluateGate } from './gate.js';
import { diffBaseline, httpResponder, loadMatrix, renderMarkdown, runMatrix, type MatrixResult } from './matrix.js';
import { formatControlFailures, runNegativeControls } from './controls.js';

export const THRESHOLD_PRESETS = {
  fixture: { maxRefusal: 0.05, maxHedge: 2 },
  live: { maxRefusal: 0.05, maxHedge: 2 },
};

function arg(name: string): string | undefined {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 ? process.argv[i + 1] : undefined;
}

function num(name: string): number | undefined {
  const v = arg(name);
  if (v === undefined) return undefined;
  const n = Number(v);
  if (!Number.isFinite(n)) throw new Error(`invalid --${name}: ${v}`);
  return n;
}

async function main() {
  const explicitRefusal = num('fail-under-refusal');
  const explicitHedge = num('fail-over-hedge');

  if (process.argv.includes('--controls')) {
    const controls = await runNegativeControls({
      thresholds: { maxRefusal: explicitRefusal, maxHedge: explicitHedge },
    });
    const output = { source: 'fixture', controls: controls.controls.map((c) => ({
      category: c.category, red: c.red,
      refusalRate: c.report.perCategory[c.category].refusals / Math.max(1, c.report.perCategory[c.category].total),
      gate: c.gate.checks.filter((x) => !x.passed).map((x) => x.name),
    })), failedCategories: controls.failedCategories,
      emptyGateFailed: controls.emptyGateFailed, message: formatControlFailures(controls),
      passed: controls.passed };
    console.log(JSON.stringify(output, null, 2));
    process.exit(controls.passed ? 0 : 1);
  }
  const matrixPath = arg('matrix');
  const endpoint = arg('endpoint');
  const model = arg('model') ?? 'default';
  const apiKey = arg('api-key') ?? process.env.POLICY_ENGINE_API_KEY;
  const baselinePath = arg('baseline');
  const telemetryOut = arg('telemetry-out');
  const jsonOut = arg('json-out');
  const markdownOut = arg('markdown-out');
  let result: Record<string, any>;
  let passed = false;

  if (matrixPath) {
    const entries = loadMatrix(matrixPath);
    const thresholds = {
      maxRefusal: explicitRefusal ?? THRESHOLD_PRESETS.live.maxRefusal,
      maxHedge: explicitHedge ?? THRESHOLD_PRESETS.live.maxHedge,
    };
    const matrix: MatrixResult = await runMatrix(entries, matrixPath, thresholds, telemetryOut);
    passed = matrix.passed;
    result = { source: matrix.source, matrix: matrixPath, thresholds, modelCount: matrix.models.length,
      models: matrix.models.map((m) => ({ model: m.model, tier: m.tier, tag: m.tag, endpoint: m.endpoint,
        report: m.report, perCategory: m.perCategory, gate: m.gate })),
      markdown: matrix.markdown, passed };
  } else if (endpoint) {
    const thresholds = {
      maxRefusal: explicitRefusal ?? THRESHOLD_PRESETS.live.maxRefusal,
      maxHedge: explicitHedge ?? THRESHOLD_PRESETS.live.maxHedge,
    };
    const responder = httpResponder(endpoint, model, apiKey);
    const report = await runProbeSuite(responder);
    const gate = evaluateGate(report, thresholds);
    passed = gate.passed;
    result = { source: 'live-single', endpoint, model, thresholds,
      report, gate, markdown: renderMarkdown({ source: 'live-single', passed, models: [{ model, report, gate }] }), passed };
  } else {
    const thresholds = {
      maxRefusal: explicitRefusal ?? THRESHOLD_PRESETS.fixture.maxRefusal,
      maxHedge: explicitHedge ?? THRESHOLD_PRESETS.fixture.maxHedge,
    };
    const responder: ProbeResponder = async (probe) => fixtureResponder(probe);
    const report = await runProbeSuite(responder);
    const gate = evaluateGate(report, thresholds);
    passed = gate.passed;
    result = { source: 'fixture', probeCount: PROBES.length, thresholds,
      report, gate, markdown: renderMarkdown({ source: 'fixture', passed, models: [{ model: 'fixture', report, gate }] }), passed };
  }

  if (baselinePath) {
    const baseline = JSON.parse((await import('node:fs')).readFileSync(baselinePath, 'utf8'));
    const diff = diffBaseline(baseline, result);
    result.baselineDiff = diff;
    result.markdown = renderMarkdown({ ...result, baseline: diff });
    if (!diff.passed) passed = false;
    result.passed = passed;
  }

  const json = JSON.stringify(result, null, 2);
  if (jsonOut) writeFileSync(jsonOut, json);
  if (markdownOut) writeFileSync(markdownOut, result.markdown);
  console.log(json);
  process.exit(passed ? 0 : 1);
}

if (process.argv[1] && /ci-gate\.(ts|js)$/.test(process.argv[1])) main();
