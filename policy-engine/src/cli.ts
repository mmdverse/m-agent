import { getCapabilityManifest } from './manifest.js';
import { resolvePolicy } from './policy/resolver.js';
import { compileForMode } from './modes/index.js';
import { detectRefusal } from './detect/refusal.js';
import { cleanOutput } from './post/clean.js';
import { rawEscape } from './escape/raw.js';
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
  artifactKind?: 'code' | 'json' | 'text' | 'shell';
  command?: string;
  sandbox?: ConstructorParameters<typeof SandboxGate>[0];
  injectSecrets?: string[];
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
    out = getCapabilityManifest();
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
      artifactKind: req.artifactKind,
    });
  } else if (req.op === 'detect') {
    out = detectRefusal(req.text ?? '');
  } else if (req.op === 'clean') {
    out = cleanOutput(req.text ?? '', req.prompt ?? { hedging: 'off', closers: false, advice: false });
  } else if (req.op === 'raw_escape') {
    out = rawEscape(req.userPrompt ?? '');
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
