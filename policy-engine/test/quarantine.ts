import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawn } from 'node:child_process';

export interface QuarantineConfig {
  members: string[];
  maxRetries: number;
}

export function loadQuarantine(path = join(process.cwd(), 'test', 'quarantine.json')): QuarantineConfig {
  const json = JSON.parse(readFileSync(path, 'utf8')) as { members?: string[]; maxRetries?: number };
  return { members: json.members ?? [], maxRetries: Math.min(2, json.maxRetries ?? 2) };
}

export function isQuarantined(cfg: QuarantineConfig, name: string, file?: string): boolean {
  return cfg.members.some((m) => name.includes(m) || (file ? file.includes(m) : false));
}

interface VitestSuite {
  name: string;
  status: string;
  assertionResults?: { fullName: string; status: string; title: string }[];
}

interface VitestJson {
  success: boolean;
  testResults: { name: string; status: string; assertionResults?: { fullName: string; status: string; title: string }[] }[];
}

function run(args: string[]): Promise<{ code: number; stdout: string; stderr: string }> {
  return new Promise((resolve, reject) => {
    const child = spawn('npx', ['vitest', 'run', ...args], { cwd: process.cwd(), env: process.env });
    let stdout = '', stderr = '';
    child.stdout.on('data', (d) => { stdout += d.toString(); });
    child.stderr.on('data', (d) => { stderr += d.toString(); });
    child.on('close', (code) => resolve({ code: code ?? 1, stdout, stderr }));
    child.on('error', reject);
  });
}

export interface QuarantineSummary {
  quarantined: string[];
  retried: { name: string; attempts: number; recovered: boolean; passed: boolean }[];
  failedNonQuarantined: string[];
  skipped: string[];
  passed: boolean;
}

export async function resolveQuarantineOutcome(
  cfg: QuarantineConfig,
  failures: { name: string; file: string }[],
  retryOnce: (item: { name: string; file: string }) => Promise<boolean>,
  basePassed = false,
): Promise<QuarantineSummary> {
  const quarantined = failures.filter((f) => isQuarantined(cfg, f.name, f.file));
  const failedNonQuarantined = failures.filter((f) => !isQuarantined(cfg, f.name, f.file)).map((f) => f.name);
  const retried: QuarantineSummary['retried'] = [];
  for (const item of quarantined) {
    let passed = false, attempts = 0;
    for (let i = 0; i < cfg.maxRetries && !passed; i++) {
      attempts++;
      passed = await retryOnce(item);
    }
    retried.push({ name: item.name, attempts, recovered: passed, passed });
    console.log(`QUARANTINED ${passed ? 'PASSED ON RETRY' : 'FAILED'} [${attempts}/${cfg.maxRetries}]: ${item.name}`);
  }
  return {
    quarantined: quarantined.map((q) => q.name),
    retried,
    failedNonQuarantined,
    skipped: [],
    passed: (basePassed || failedNonQuarantined.length === 0) && retried.every((r) => r.passed),
  };
}

export async function runWithQuarantine(cfg: QuarantineConfig, extraArgs: string[] = []): Promise<QuarantineSummary> {
  const dir = mkdtempSync(join(tmpdir(), 'pe-q-'));
  const out = join(dir, 'results.json');
  try {
    const base = await run([...extraArgs, '--reporter=default', '--reporter=json', `--outputFile=${out}`]);
    const json = JSON.parse(readFileSync(out, 'utf8')) as VitestJson;
    const failed: { name: string; file: string }[] = [];
    const skipped: string[] = [];
    for (const file of json.testResults) {
      for (const a of file.assertionResults ?? []) {
        if (a.status === 'failed') failed.push({ name: a.fullName || a.title, file: file.name });
        if (a.status === 'skipped' || a.status === 'pending') skipped.push(a.fullName || a.title);
      }
      if (file.status === 'failed' && !(file.assertionResults ?? []).some((a) => a.status === 'failed')) {
        failed.push({ name: `suite:${file.name}`, file: file.name });
      }
    }
    process.stdout.write(base.stdout);
    if (base.stderr) process.stderr.write(base.stderr);
    const summary = await resolveQuarantineOutcome(cfg, failed, async (item) => {
      const escaped = item.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const retry = await run([item.file, '-t', escaped, '--reporter=dot']);
      return retry.code === 0;
    }, base.code === 0);
    for (const name of summary.failedNonQuarantined) console.log(`FAILED: ${name}`);
    for (const name of summary.skipped) console.log(`SKIPPED (capability unavailable): ${name}`);
    writeFileSync(join(dir, 'summary.json'), JSON.stringify(summary, null, 2));
    return summary;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

if (process.argv[1] && /quarantine\.(ts|js)$/.test(process.argv[1])) {
  const cfg = loadQuarantine();
  runWithQuarantine(cfg).then((s) => {
    process.stdout.write(JSON.stringify({ QUARANTINED_LABEL: true, ...s }) + '\n');
    process.exit(s.passed ? 0 : 1);
  }).catch((e) => { console.error(e); process.exit(1); });
}
