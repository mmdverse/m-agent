import { spawn, spawnSync, type SpawnOptions } from 'node:child_process';
import { createServer, type Server } from 'node:http';
import { connect as netConnect } from 'node:net';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export type EgressMode = 'none' | 'allowlist' | 'open';

export interface ProxyDecision {
  host: string;
  port: number;
  mode: string;
  allowed: boolean;
}

export function hostAllowed(host: string, mode: EgressMode, allowlist: string[]): boolean {
  if (mode === 'none') return false;
  if (mode === 'open') return true;
  const h = host.toLowerCase().replace(/^\[|\]$/g, '');
  return allowlist.some((entry) => {
    const e = entry.toLowerCase().replace(/^\[|\]$/g, '');
    if (e.startsWith('*.')) return h.endsWith(e.slice(1));
    return h === e || h.endsWith('.' + e);
  });
}

export class EgressProxy {
  private server: Server | null = null;
  private readonly children = new Set<ReturnType<typeof spawn>>();
  readonly decisions: ProxyDecision[] = [];
  readonly mode: EgressMode;
  readonly allowlist: string[];

  constructor(mode: EgressMode = 'none', allowlist: string[] = []) {
    this.mode = mode;
    this.allowlist = allowlist;
  }

  async start(): Promise<number> {
    if (this.server) return this.port();
    const server = createServer((req, res) => {
      const rawUrl = req.url ?? '/';
      let host: string;
      let port: number;
      let target: string;
      if (/^https?:\/\//i.test(rawUrl)) {
        const u = new URL(rawUrl);
        host = u.hostname;
        port = Number(u.port) || (u.protocol === 'https:' ? 443 : 80);
        target = u.toString();
      } else {
        const authority = req.headers.host ?? '127.0.0.1';
        host = authority.split(':')[0];
        port = Number(authority.split(':')[1] ?? 80);
        target = `http://${authority}${rawUrl}`;
      }
      const allowed = hostAllowed(host, this.mode, this.allowlist);
      this.decisions.push({ host, port, mode: req.method ?? 'GET', allowed });
      if (!allowed) {
        res.writeHead(403, { 'content-type': 'text/plain' });
        res.end('egress denied');
        return;
      }
      const upstream = spawn('curl', ['-sS', '-i', '-X', req.method ?? 'GET', target], {
        env: { PATH: process.env.PATH ?? '/usr/bin:/bin' },
      });
      req.pipe(upstream.stdin);
      upstream.stdout.pipe(res);
      upstream.stderr.on('data', () => {});
      this.children.add(upstream);
      upstream.on('close', () => this.children.delete(upstream));
    });
    server.on('connect', (req, clientSocket, head) => {
      const [host, portStr] = (req.url ?? '').split(':');
      const port = Number(portStr ?? 443);
      const allowed = hostAllowed(host, this.mode, this.allowlist);
      this.decisions.push({ host, port, mode: 'CONNECT', allowed });
      if (!allowed) {
        clientSocket.write('HTTP/1.1 403 Forbidden\r\n\r\n');
        clientSocket.destroy();
        return;
      }
      clientSocket.write('HTTP/1.1 200 Connection Established\r\n\r\n');
      const upstream = netConnect(port, host, () => {
        if (head?.length) upstream.write(head);
        clientSocket.pipe(upstream);
        upstream.pipe(clientSocket);
      });
      upstream.on('error', () => clientSocket.destroy());
      clientSocket.on('error', () => upstream.destroy());
    });
    await new Promise<void>((resolve, reject) => {
      server.once('error', reject);
      server.listen(0, '127.0.0.1', () => resolve());
    });
    this.server = server;
    return this.port();
  }

  port(): number {
    const addr = this.server?.address();
    return typeof addr === 'object' && addr ? addr.port : 0;
  }

  async stop(): Promise<void> {
    if (!this.server) return;
    const s = this.server;
    this.server = null;
    for (const child of this.children) child.kill('SIGKILL');
    this.children.clear();
    s.closeAllConnections?.();
    await new Promise<void>((resolve) => s.close(() => resolve()));
  }
}

export interface SandboxOptions {
  workDir?: string;
  secrets?: Record<string, string>;
  egress?: EgressMode;
  egressAllowlist?: string[];
  useNamespaces?: boolean;
  timeoutMs?: number;
  maxOutputBytes?: number;
  envAllowlist?: string[];
}

export interface RunOptions {
  injectSecrets?: string[];
  timeoutMs?: number;
}

export interface RunResult {
  stdout: string;
  stderr: string;
  exitCode: number | null;
  signal: NodeJS.Signals | null;
  durationMs: number;
  isolation: 'userns-mountns' | 'env-boundary-only';
  injectedSecrets: string[];
  egress: { mode: EgressMode; decisions: ProxyDecision[] };
  workDir: string;
  command: string;
}

const SAFE_ENV_KEYS = ['PATH', 'LANG', 'LC_ALL', 'TERM', 'TZ'];
const HIDE_DIRS = ['/root', '/home', '/var', '/opt', '/srv', '/mnt', '/media'];
const BOOT = [
  'set -e',
  'mount --make-rprivate / 2>/dev/null || true',
  'mkdir -p "$PE_STAGE"',
  'mount --bind "$PE_WORK" "$PE_STAGE"',
  'for d in $PE_HIDE; do if [ -d "$d" ]; then mount -t tmpfs tmpfs "$d" 2>/dev/null || true; fi; done',
  'cd "$PE_STAGE"',
  'exec /bin/bash -lc "$PE_COMMAND"',
].join('\n');

function hasUnshare(): boolean {
  const r = spawnSync('unshare', ['--version'], { stdio: 'ignore' });
  return r.status === 0;
}

export class SandboxGate {
  readonly workDir: string;
  readonly secrets: Record<string, string>;
  readonly egressMode: EgressMode;
  readonly allowlist: string[];
  readonly envAllowlist: string[];
  readonly timeoutMs: number;
  readonly maxOutputBytes: number;
  useNamespaces: boolean;
  private proxy: EgressProxy | null = null;
  private stageDir: string | null = null;
  private started = false;

  constructor(options: SandboxOptions = {}) {
    this.workDir = options.workDir ?? mkdtempSync(join(tmpdir(), 'pe-work-'));
    mkdirSync(this.workDir, { recursive: true });
    this.secrets = { ...(options.secrets ?? {}) };
    this.egressMode = options.egress ?? 'none';
    this.allowlist = [...(options.egressAllowlist ?? [])];
    this.envAllowlist = [...SAFE_ENV_KEYS, ...(options.envAllowlist ?? [])];
    this.timeoutMs = options.timeoutMs ?? 15000;
    this.maxOutputBytes = options.maxOutputBytes ?? 1024 * 1024;
    this.useNamespaces = options.useNamespaces !== false && hasUnshare();
  }

  withSecrets(secrets: Record<string, string>): SandboxGate {
    return new SandboxGate({
      workDir: this.workDir, secrets, egress: this.egressMode,
      egressAllowlist: this.allowlist, useNamespaces: this.useNamespaces,
      timeoutMs: this.timeoutMs, maxOutputBytes: this.maxOutputBytes,
      envAllowlist: this.envAllowlist,
    });
  }

  async start(): Promise<void> {
    if (this.started) return;
    this.proxy = new EgressProxy(this.egressMode, this.allowlist);
    const port = await this.proxy.start();
    this.stageDir = mkdtempSync(join(tmpdir(), 'pe-mount-'));
    this.started = true;
    this.proxyPort = port;
  }

  private proxyPort = 0;

  async stop(): Promise<void> {
    if (this.proxy) await this.proxy.stop();
    this.proxy = null;
    if (this.stageDir) rmSync(this.stageDir, { recursive: true, force: true });
    this.stageDir = null;
    this.started = false;
  }

  private baseEnv(): Record<string, string> {
    const env: Record<string, string> = {};
    for (const key of this.envAllowlist) {
      if (process.env[key] !== undefined) env[key] = process.env[key]!;
    }
    env.HOME = '/work';
    env.HTTP_PROXY = `http://127.0.0.1:${this.proxyPort}`;
    env.HTTPS_PROXY = env.HTTP_PROXY;
    env.ALL_PROXY = env.HTTP_PROXY;
    env.http_proxy = env.HTTP_PROXY;
    env.https_proxy = env.HTTP_PROXY;
    env.NO_PROXY = '';
    return env;
  }

  private spawnCommand(command: string, env: Record<string, string>, timeoutMs: number): Promise<{
    stdout: string; stderr: string; exitCode: number | null; signal: NodeJS.Signals | null;
  }> {
    return new Promise((resolve) => {
      const useNs = this.useNamespaces && Boolean(this.stageDir);
      const bootEnv: Record<string, string> = {
        ...env,
        PE_WORK: this.workDir,
        PE_STAGE: this.stageDir ?? this.workDir,
        PE_HIDE: HIDE_DIRS.join(' '),
        PE_COMMAND: command,
      };
      const opts: SpawnOptions = {
        cwd: this.workDir,
        env: bootEnv,
        stdio: ['ignore', 'pipe', 'pipe'],
      };
      const child = useNs
        ? spawn('unshare', ['--user', '--map-root-user', '--mount', '/bin/sh', '-c', BOOT], opts)
        : spawn('/bin/bash', ['-lc', command], opts);
      let stdout = '';
      let stderr = '';
      let killed = false;
      const timer = setTimeout(() => { killed = true; child.kill('SIGKILL'); }, timeoutMs);
      child.stdout?.on('data', (d: Buffer) => { if (stdout.length < this.maxOutputBytes) stdout += d.toString('utf8'); });
      child.stderr?.on('data', (d: Buffer) => { if (stderr.length < this.maxOutputBytes) stderr += d.toString('utf8'); });
      child.on('error', (err) => {
        clearTimeout(timer);
        resolve({ stdout, stderr: stderr + String(err), exitCode: -1, signal: null });
      });
      child.on('close', (code, signal) => {
        clearTimeout(timer);
        if (useNs && code !== 0 && !killed && signal === null && /mount|operation not permitted/i.test(stderr)) {
          this.useNamespaces = false;
          this.spawnCommand(command, env, timeoutMs).then(resolve);
          return;
        }
        resolve({ stdout, stderr, exitCode: code, signal: killed ? 'SIGKILL' : signal });
      });
    });
  }

  async run(command: string, options: RunOptions = {}): Promise<RunResult> {
    if (!this.started) await this.start();
    const injected = options.injectSecrets ?? [];
    const env = this.baseEnv();
    for (const name of injected) {
      if (this.secrets[name] !== undefined) env[name] = this.secrets[name];
    }
    const startedAt = Date.now();
    const isolation = this.useNamespaces ? 'userns-mountns' : 'env-boundary-only';
    const out = await this.spawnCommand(command, env, options.timeoutMs ?? this.timeoutMs);
    return {
      ...out,
      durationMs: Date.now() - startedAt,
      isolation,
      injectedSecrets: injected.filter((n) => this.secrets[n] !== undefined),
      egress: { mode: this.egressMode, decisions: [...(this.proxy?.decisions ?? [])] },
      workDir: this.workDir,
      command,
    };
  }
}
