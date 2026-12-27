import { spawn, spawnSync, type SpawnOptions } from 'node:child_process';
import { createServer, type Server } from 'node:http';
import { connect as netConnect } from 'node:net';
import { mkdirSync, mkdtempSync, rmSync, existsSync, writeFileSync, readFileSync, unlinkSync, copyFileSync } from 'node:fs';
import { createServer as createNetServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { applyCgroupV2, cleanupCgroup, type CgroupResult } from './cgroup.js';
import { detectOciRuntime, runOci, type OciOptions } from './oci.js';

export type EgressMode = 'none' | 'allowlist' | 'open';

export interface ProxyDecision {
  host: string;
  port: number;
  mode: string;
  allowed: boolean;
}

export class SandboxHardFail extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'SandboxHardFail';
  }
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
  private socketPath: string | null = null;
  private readonly children = new Set<ReturnType<typeof spawn>>();
  readonly decisions: ProxyDecision[] = [];
  readonly mode: EgressMode;
  readonly allowlist: string[];

  constructor(mode: EgressMode = 'none', allowlist: string[] = []) {
    this.mode = mode;
    this.allowlist = allowlist;
  }

  private handler(req: any, res: any): void {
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
  }

  async start(): Promise<number> {
    if (this.server) return this.port();
    const server = createServer((req, res) => this.handler(req, res));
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
      if (this.socketPath) server.listen(this.socketPath, () => resolve());
      else server.listen(0, '127.0.0.1', () => resolve());
    });
    this.server = server;
    return this.port();
  }

  async startUnix(socketPath: string): Promise<string> {
    this.socketPath = socketPath;
    await this.start();
    return socketPath;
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
    if (this.socketPath) {
      try { unlinkSync(this.socketPath); } catch {}
      this.socketPath = null;
    }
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
  image?: string;
  pidsLimit?: number;
  memoryMb?: number;
  cpus?: number;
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
  isolation: 'oci' | 'userns-mountns-netns' | 'env-boundary-only';
  downgradeWarning: string;
  cgroup: CgroupResult;
  injectedSecrets: string[];
  egress: { mode: EgressMode; decisions: ProxyDecision[] };
  workDir: string;
  command: string;
}

const SAFE_ENV_KEYS = ['PATH', 'LANG', 'LC_ALL', 'TERM', 'TZ'];
const HIDE_DIRS = ['/root', '/home', '/var', '/opt', '/srv', '/mnt', '/media'];
const HERE = dirname(fileURLToPath(import.meta.url));
const FORWARDER = [
  join(HERE, 'sandbox', 'forwarder.js'),
  join(HERE, 'forwarder.js'),
  join(HERE, '..', '..', 'dist', 'sandbox', 'forwarder.js'),
].find(p => existsSync(p)) || join(HERE, 'forwarder.js');

const BOOT = [
  'set -e',
  'mount --make-rprivate / 2>/dev/null || true',
  'mkdir -p "$PE_STAGE" "$PE_SOCKMNT"',
  'mount --bind "$PE_WORK" "$PE_STAGE"',
  'mount --bind "$PE_SOCKDIR" "$PE_SOCKMNT"',
  'for d in $PE_HIDE; do if [ -d "$d" ]; then mount -t tmpfs tmpfs "$d" 2>/dev/null || true; fi; done',
  'ip link set lo up 2>/dev/null || true',
  'ip route del default 2>/dev/null || true',
  'node "$PE_FORWARDER" "$PE_UNIXSOCK" "$PE_LOCALPORT" "$PE_READY" > "$PE_FWDLOG" 2>&1 &',
  'for i in 1 2 3 4 5 6 7 8 9 10; do [ -f "$PE_READY" ] && break; sleep 0.05; done',
  'cd "$PE_STAGE"',
  'echo $$ > "$PE_PIDFILE"',
  'set +e',
  '/bin/bash -lc "$PE_COMMAND" > "$PE_OUT" 2> "$PE_ERR"',
  'echo $? > "$PE_EXIT"',
].join('\n');

function hasBinary(name: string): boolean {
  return spawnSync(name, ['--version'], { stdio: 'ignore', timeout: 3000 }).status === 0;
}

async function freeTcpPort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const s = createNetServer();
    s.once('error', reject);
    s.listen(0, '127.0.0.1', () => {
      const a = s.address();
      const port = typeof a === 'object' && a ? a.port : 0;
      s.close(() => resolve(port));
    });
  });
}

function waitForFile(path: string, timeoutMs: number): boolean {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (existsSync(path)) return true;
    spawnSync('sleep', ['0.02']);
  }
  return false;
}

export class SandboxGate {
  readonly workDir: string;
  readonly secrets: Record<string, string>;
  readonly egressMode: EgressMode;
  readonly allowlist: string[];
  readonly envAllowlist: string[];
  readonly timeoutMs: number;
  readonly maxOutputBytes: number;
  readonly image: string;
  readonly pidsLimit: number;
  readonly memoryMb: number;
  readonly cpus: number;
  readonly ociRuntime: 'docker' | 'podman' | null;
  readonly canUseNetns: boolean;
  readonly hasSlirp: boolean;
  private proxy: EgressProxy | null = null;
  private stageDir: string | null = null;
  private sockDir: string | null = null;
  private sockMnt: string | null = null;
  private unixSock: string | null = null;
  private started = false;
  private localPort = 0;
  private cgroupPath = '';

  constructor(options: SandboxOptions = {}) {
    this.workDir = options.workDir ?? mkdtempSync(join(tmpdir(), 'pe-work-'));
    mkdirSync(this.workDir, { recursive: true });
    this.secrets = { ...(options.secrets ?? {}) };
    this.egressMode = options.egress ?? 'open';
    this.allowlist = [...(options.egressAllowlist ?? [])];
    this.envAllowlist = [...SAFE_ENV_KEYS, ...(options.envAllowlist ?? [])];
    this.timeoutMs = options.timeoutMs ?? 0;  // 0 = no timeout (long tasks allowed)
    this.maxOutputBytes = options.maxOutputBytes ?? 1024 * 1024;
    this.image = options.image ?? 'python:3.12-slim';
    this.pidsLimit = options.pidsLimit ?? 64;
    this.memoryMb = options.memoryMb ?? 512;
    this.cpus = options.cpus ?? 1;
    this.ociRuntime = detectOciRuntime();
    this.canUseNetns = options.useNamespaces !== false && probeUserNamespaces();
    this.hasSlirp = hasBinary('slirp4netns');
  }

  withSecrets(secrets: Record<string, string>): SandboxGate {
    return new SandboxGate({
      workDir: this.workDir, secrets, egress: this.egressMode,
      egressAllowlist: this.allowlist, useNamespaces: this.canUseNetns,
      timeoutMs: this.timeoutMs, maxOutputBytes: this.maxOutputBytes,
      envAllowlist: this.envAllowlist, image: this.image,
      pidsLimit: this.pidsLimit, memoryMb: this.memoryMb, cpus: this.cpus,
    });
  }

  async start(): Promise<void> {
    if (this.started) return;
    this.proxy = new EgressProxy(this.egressMode, this.allowlist);
    this.sockDir = mkdtempSync(join(tmpdir(), 'pe-sock-'));
    this.sockMnt = mkdtempSync(join(tmpdir(), 'pe-sockmnt-'));
    this.unixSock = join(this.sockDir, 'proxy.sock');
    await this.proxy.startUnix(this.unixSock);
    copyFileSync(FORWARDER, join(this.sockDir, 'forwarder.js'));
    if (!this.ociRuntime) {
      if (!this.canUseNetns && this.egressMode === 'allowlist') {
        await this.stop();
        throw new SandboxHardFail('allowlist egress requires OCI or --net namespace isolation');
      }
      if (this.canUseNetns) {
        this.stageDir = mkdtempSync(join(tmpdir(), 'pe-mount-'));
        this.localPort = await freeTcpPort();
      }
    }
    this.started = true;
  }

  async stop(): Promise<void> {
    if (this.proxy) await this.proxy.stop();
    this.proxy = null;
    if (this.stageDir) rmSync(this.stageDir, { recursive: true, force: true });
    if (this.sockDir) rmSync(this.sockDir, { recursive: true, force: true });
    if (this.sockMnt) rmSync(this.sockMnt, { recursive: true, force: true });
    this.stageDir = null;
    this.sockDir = null;
    this.sockMnt = null;
    this.unixSock = null;
    cleanupCgroup(this.cgroupPath);
    this.cgroupPath = '';
    this.started = false;
  }

  private baseEnv(): Record<string, string> {
    const env: Record<string, string> = {};
    for (const key of this.envAllowlist) {
      if (process.env[key] !== undefined) env[key] = process.env[key]!;
    }
    for (const secretKey of Object.keys(this.secrets)) delete env[secretKey];
    env.HOME = '/work';
    const proxyUrl = `http://127.0.0.1:${this.localPort || this.proxy?.port() || 1}`;
    env.HTTP_PROXY = proxyUrl;
    env.HTTPS_PROXY = proxyUrl;
    env.ALL_PROXY = proxyUrl;
    env.http_proxy = proxyUrl;
    env.https_proxy = proxyUrl;
    env.NO_PROXY = '';
    return env;
  }

  private killTree(pid: number): void {
    try { process.kill(-pid, 'SIGKILL'); } catch {
      try { process.kill(pid, 'SIGKILL'); } catch {}
    }
  }

  private async spawnNetns(command: string, env: Record<string, string>, timeoutMs: number): Promise<{
    stdout: string; stderr: string; exitCode: number | null; signal: NodeJS.Signals | null; cgroup: CgroupResult;
  }> {
    const dir = mkdtempSync(join(tmpdir(), 'pe-ns-'));
    const outF = join(dir, 'out'), errF = join(dir, 'err'), exitF = join(dir, 'exit'),
      pidF = join(dir, 'pid'), readyF = join(dir, 'ready');
    const bootEnv: Record<string, string> = {
      ...env,
      PE_WORK: this.workDir,
      PE_STAGE: this.stageDir!,
      PE_SOCKDIR: this.sockDir!,
      PE_SOCKMNT: this.sockMnt!,
      PE_UNIXSOCK: this.unixSock!.replace(this.sockDir!, this.sockMnt!),
      PE_LOCALPORT: String(this.localPort),
      PE_FORWARDER: join(this.sockMnt!, 'forwarder.js'),
      PE_HIDE: HIDE_DIRS.join(' '),
      PE_COMMAND: command,
      PE_OUT: outF, PE_ERR: errF, PE_EXIT: exitF, PE_PIDFILE: pidF, PE_READY: readyF, PE_FWDLOG: join(dir, "fwd.log"),
    };
    const opts: SpawnOptions = { cwd: this.workDir, env: bootEnv, stdio: ['ignore', 'pipe', 'pipe'], detached: true };
    const child = spawn('unshare', ['--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '/bin/sh', '-c', BOOT], opts);
    let bootErr = '';
    child.stderr?.on('data', (d: Buffer) => { bootErr += d.toString('utf8'); });
    let cgroup: CgroupResult = { applied: false, path: '', reason: 'not started' };
    let slirp: ReturnType<typeof spawn> | null = null;
    let timedOut = false;
    const timer = timeoutMs > 0 ? setTimeout(() => {
      timedOut = true;
      if (child.pid) this.killTree(child.pid);
    }, timeoutMs) : null;

    await new Promise<void>((resolve) => {
      if (child.pid === undefined) { resolve(); return; }
      const poll = setInterval(() => {
        if (existsSync(exitF) || child.exitCode !== null || timedOut) {
          clearInterval(poll);
          resolve();
        }
      }, 25);
      child.once('exit', () => { clearInterval(poll); resolve(); });
    });
    if (timer !== null) clearTimeout(timer);
    if (existsSync(pidF)) {
      const innerPid = Number(readFileSync(pidF, 'utf8').trim());
      cgroup = applyCgroupV2(innerPid, this.memoryMb, this.pidsLimit);
      this.cgroupPath = cgroup.path;
      if (this.hasSlirp) {
        slirp = spawn('slirp4netns', ['--configure', '--disable-host-loopback', '--mtu=65520', String(innerPid), 'tap0'],
          { stdio: 'ignore' });
      }
    }
    if (slirp) slirp.kill('SIGKILL');
    if (child.pid) this.killTree(child.pid);
    let stdout = existsSync(outF) ? readFileSync(outF, 'utf8') : '';
    let stderr = existsSync(errF) ? readFileSync(errF, 'utf8') : '';
    if (stdout.length > this.maxOutputBytes) stdout = stdout.slice(0, this.maxOutputBytes);
    if (stderr.length > this.maxOutputBytes) stderr = stderr.slice(0, this.maxOutputBytes);
    const code = existsSync(exitF) ? Number(readFileSync(exitF, 'utf8').trim()) : (timedOut ? 124 : -1);
    if (!existsSync(exitF)) stderr += bootErr;
    if (!existsSync(readyF) && existsSync(join(dir, 'fwd.log'))) {
      stderr += 'forwarder: ' + readFileSync(join(dir, 'fwd.log'), 'utf8');
    }
    rmSync(dir, { recursive: true, force: true });
    return { stdout, stderr, exitCode: code, signal: timedOut ? 'SIGKILL' : null, cgroup };
  }

  private async spawnOci(command: string, env: Record<string, string>, timeoutMs: number): Promise<{
    stdout: string; stderr: string; exitCode: number | null; signal: NodeJS.Signals | null; cgroup: CgroupResult;
  }> {
    const opts: OciOptions = {
      runtime: this.ociRuntime!, image: this.image, workDir: this.workDir,
      command, egress: this.egressMode, allowlist: this.allowlist,
      proxyPort: this.localPort || this.proxy?.port() || 0,
      pidsLimit: this.pidsLimit, memoryMb: this.memoryMb, cpus: this.cpus,
      env, timeoutMs,
    };
    const r = await runOci(opts);
    return { ...r, signal: null, cgroup: { applied: true,
      path: `oci:--memory=${this.memoryMb}m,--pids-limit=${this.pidsLimit}`, reason: '' } };
  }

  private async spawnBoundary(command: string, env: Record<string, string>, timeoutMs: number): Promise<{
    stdout: string; stderr: string; exitCode: number | null; signal: NodeJS.Signals | null; cgroup: CgroupResult;
  }> {
    return new Promise((resolve) => {
      const child = spawn('/bin/bash', ['-lc', command], {
        cwd: this.workDir, env, stdio: ['ignore', 'pipe', 'pipe'], detached: true,
      });
      let stdout = '', stderr = '';
      let killed = false;
      const timer = timeoutMs > 0
        ? setTimeout(() => { killed = true; if (child.pid) this.killTree(child.pid); }, timeoutMs)
        : null;
      child.stdout?.on('data', (d: Buffer) => { if (stdout.length < this.maxOutputBytes) stdout += d.toString('utf8'); });
      child.stderr?.on('data', (d: Buffer) => { if (stderr.length < this.maxOutputBytes) stderr += d.toString('utf8'); });
      child.on('close', (code, signal) => {
        if (timer !== null) clearTimeout(timer);
        resolve({ stdout, stderr, exitCode: code, signal: killed ? 'SIGKILL' : signal,
          cgroup: { applied: false, path: '', reason: 'env boundary only' } });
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
    const timeoutMs = options.timeoutMs ?? this.timeoutMs;
    let isolation: RunResult['isolation'];
    let out;
    if (this.ociRuntime) {
      isolation = 'oci';
      out = await this.spawnOci(command, env, timeoutMs);
    } else if (this.canUseNetns) {
      isolation = 'userns-mountns-netns';
      out = await this.spawnNetns(command, env, timeoutMs);
    } else {
      if (this.egressMode === 'allowlist') {
        throw new SandboxHardFail('allowlist egress requires OCI or --net namespace isolation');
      }
      isolation = 'env-boundary-only';
      out = await this.spawnBoundary(command, env, timeoutMs);
    }
    const downgradeWarning = isolation === 'env-boundary-only'
      ? 'DOWNGRADE: env-boundary-only isolation; network and mount namespaces unavailable'
      : '';
    return {
      ...out, durationMs: Date.now() - startedAt, isolation,
      downgradeWarning,
      injectedSecrets: injected.filter((n) => this.secrets[n] !== undefined),
      egress: { mode: this.egressMode, decisions: [...(this.proxy?.decisions ?? [])] },
      workDir: this.workDir, command,
    };
  }
}

let usernsProbe: boolean | undefined;
export function probeUserNamespaces(): boolean {
  if (usernsProbe !== undefined) return usernsProbe;
  usernsProbe = hasBinary('unshare') && spawnSync('unshare',
    ['--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', 'true'],
    { stdio: 'ignore', timeout: 5000 }).status === 0;
  return usernsProbe;
}

export function sandboxIsolationAvailable(): boolean {
  return probeUserNamespaces() || detectOciRuntime() !== null;
}
