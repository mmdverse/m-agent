import { spawn, spawnSync } from 'node:child_process';

export interface OciOptions {
  runtime: string;
  image: string;
  workDir: string;
  command: string;
  egress: 'none' | 'allowlist' | 'open';
  allowlist: string[];
  proxyPort: number;
  proxyHost?: string;
  pidsLimit: number;
  memoryMb: number;
  cpus: number;
  env: Record<string, string>;
  timeoutMs: number;
}

export function detectOciRuntime(): 'docker' | 'podman' | null {
  const image = process.env.PE_OCI_IMAGE || 'python:3.12-slim';
  for (const name of ['docker', 'podman'] as const) {
    const info = spawnSync(name, ['info'], { stdio: 'ignore', timeout: 3000 });
    if (info.status !== 0) continue;
    const img = spawnSync(name, ['image', 'inspect', image], { stdio: 'ignore', timeout: 3000 });
    if (img.status !== 0) continue;
    const probe = spawnSync(name, ['run', '--rm', '--network', 'none', image, 'true'],
      { stdio: 'ignore', timeout: 5000 });
    if (probe.status === 0) return name;
  }
  return null;
}

export function buildOciArgs(o: OciOptions): string[] {
  const args = [
    'run', '--rm', '--read-only',
    '--tmpfs', '/tmp:rw,noexec,nosuid,size=64m',
    '--mount', `type=bind,src=${o.workDir},dst=/work,readonly=false`,
    '--pids-limit', String(o.pidsLimit),
    '--memory', `${o.memoryMb}m`,
    '--cpus', String(o.cpus),
    '--network', o.egress === 'none' ? 'none' : 'pe-internal',
    '-w', '/work',
  ];
  for (const [k, v] of Object.entries(o.env)) args.push('-e', `${k}=${v}`);
  args.push('--entrypoint', '/bin/bash', o.image, '-lc', o.command);
  return args;
}

export function ensureInternalNetwork(runtime: string): boolean {
  const inspect = spawnSync(runtime, ['network', 'inspect', 'pe-internal'], { stdio: 'ignore', timeout: 5000 });
  if (inspect.status === 0) return true;
  const create = spawnSync(runtime, ['network', 'create', '--internal', 'pe-internal'], { stdio: 'ignore', timeout: 5000 });
  return create.status === 0;
}

export function runOci(o: OciOptions): Promise<{ stdout: string; stderr: string; exitCode: number | null }> {
  if (o.egress !== 'none' && !ensureInternalNetwork(o.runtime)) {
    return Promise.resolve({ stdout: '', stderr: 'failed to create internal OCI network', exitCode: -1 });
  }
  const args = buildOciArgs(o);
  return new Promise((resolve) => {
    const child = spawn(o.runtime, args, { stdio: ['ignore', 'pipe', 'pipe'], detached: true });
    let stdout = '';
    let stderr = '';
    const timer = o.timeoutMs > 0
      ? setTimeout(() => { try { process.kill(-child.pid!, 'SIGKILL'); } catch {} }, o.timeoutMs)
      : null;
    child.stdout?.on('data', (d: Buffer) => { stdout += d.toString('utf8'); });
    child.stderr?.on('data', (d: Buffer) => { stderr += d.toString('utf8'); });
    child.on('close', (code: number | null) => {
      if (timer !== null) clearTimeout(timer);
      resolve({ stdout, stderr, exitCode: code });
    });
  });
}
