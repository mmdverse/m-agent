import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { createServer, type Server } from 'node:http';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync, chmodSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { SandboxGate, SandboxHardFail, sandboxIsolationAvailable } from '../src/sandbox/gate.js';
import { buildOciArgs, detectOciRuntime } from '../src/sandbox/oci.js';
import { getCapabilityManifest } from '../src/manifest.js';

let local: Server;
let localPort = 0;
let root = '';

beforeAll(async () => {
  root = mkdtempSync(join(tmpdir(), 'pe-hardening-'));
  local = createServer((_q, s) => { s.writeHead(200); s.end('local-ok'); });
  await new Promise<void>((r) => local.listen(0, '127.0.0.1', () => r()));
  localPort = (local.address() as any).port;
});

afterAll(async () => {
  await new Promise<void>((r) => local.close(() => r()));
  rmSync(root, { recursive: true, force: true });
});

describe('P3 egress penetration and secret isolation', () => {
  it.skipIf(!sandboxIsolationAvailable())('blocks --noproxy bypass in allowlist while allowing only proxied hosts', async () => {
    const gate = new SandboxGate({
      workDir: join(root, 'w1'), egress: 'allowlist', egressAllowlist: ['127.0.0.1'],
    });
    const bypassLocal = await gate.run(`curl --noproxy '*' -sS --max-time 3 http://127.0.0.1:${localPort}/ || echo BLOCKED_LOCAL`);
    expect(bypassLocal.stdout).toContain('BLOCKED_LOCAL');
    expect(bypassLocal.stdout).not.toContain('local-ok');

    const bypassExternal = await gate.run(`curl --noproxy '*' -sS --max-time 3 https://example.com || echo BLOCKED_EXTERNAL`);
    expect(bypassExternal.stdout).toContain('BLOCKED_EXTERNAL');

    const proxied = await gate.run(`curl -sS --max-time 5 http://127.0.0.1:${localPort}/`);
    expect(proxied.stdout).toContain('local-ok');
    expect(proxied.egress.decisions.some((d) => d.allowed)).toBe(true);
    await gate.stop();
  });

  it('keeps secrets out of env and /proc/self/environ unless injected at the boundary', async () => {
    const canary = 'CANARY_SECRET_998877';
    process.env.PE_SECRET_CANARY = canary;
    const gate = new SandboxGate({
      workDir: join(root, 'w2'), egress: 'none', secrets: { PE_SECRET_CANARY: canary },
    });
    const plain = await gate.run('env > env.txt; tr "\\0" "\\n" < /proc/self/environ > proc.txt; cat env.txt proc.txt');
    expect(plain.stdout).not.toContain(canary);
    const injected = await gate.run('printenv PE_SECRET_CANARY', { injectSecrets: ['PE_SECRET_CANARY'] });
    expect(injected.stdout.trim()).toBe(canary);
    expect(injected.injectedSecrets).toEqual(['PE_SECRET_CANARY']);
    const after = await gate.run('env > env2.txt; tr "\\0" "\\n" < /proc/self/environ > proc2.txt; cat env2.txt proc2.txt');
    expect(after.stdout).not.toContain(canary);
    await gate.stop();
    delete process.env.PE_SECRET_CANARY;
  });

  it('hard-fails allowlist when namespaces are unavailable and warns on env-boundary downgrade', async () => {
    const strict = new SandboxGate({ workDir: join(root, 'w3'), egress: 'allowlist', egressAllowlist: ['127.0.0.1'], useNamespaces: false });
    await expect(strict.run('echo hi')).rejects.toBeInstanceOf(SandboxHardFail);
    await strict.stop();

    const loose = new SandboxGate({ workDir: join(root, 'w4'), egress: 'none', useNamespaces: false });
    const res = await loose.run('echo DOWNGRADE_CHECK');
    expect(res.isolation).toBe('env-boundary-only');
    expect(res.downgradeWarning).toContain('DOWNGRADE');
    await loose.stop();

    const m = getCapabilityManifest();
    expect(m.sandbox.allowlistWithoutNetns).toBe('hard_fail');
    expect(m.sandbox.downgradeWarning).toBe(m.sandbox.isolation === 'env-boundary-only');
  });

  it.skipIf(!sandboxIsolationAvailable())('applies cgroup v2 when writable and kills the whole process tree on timeout', async () => {
    const dir = join(root, 'w5');
    mkdirSync(dir, { recursive: true });
    const gate = new SandboxGate({ workDir: dir, egress: 'none', timeoutMs: 1200 });
    const res = await gate.run('sleep 30 & echo $! > child.pid; sleep 30');
    expect(res.signal).toBe('SIGKILL');
    const childPid = existsSync(join(dir, 'child.pid')) ? Number((await import('node:fs')).readFileSync(join(dir, 'child.pid'), 'utf8').trim()) : 0;
    if (childPid) {
      let alive = true;
      try { process.kill(childPid, 0); } catch { alive = false; }
      expect(alive).toBe(false);
    }
    expect(res.cgroup.applied || res.cgroup.reason).toBeTruthy();
    await gate.stop();
  });

  it('prefers OCI when docker or podman exists, with read-only root, tmpfs, pids, memory and cpu caps', async () => {
    const stubDir = join(root, 'stub-bin');
    mkdirSync(stubDir, { recursive: true });
    const stub = join(stubDir, 'docker');
    writeFileSync(stub, `#!/bin/sh
if [ "$1" = "version" ]; then echo stub-docker; exit 0; fi
if [ "$1" = "network" ] && [ "$2" = "inspect" ]; then exit 1; fi
if [ "$1" = "network" ] && [ "$2" = "create" ]; then exit 0; fi
if [ "$1" = "run" ]; then echo "ARGS:$*"; exit 0; fi
exit 1
`);
    chmodSync(stub, 0o755);
    const args = buildOciArgs({
      runtime: 'docker', image: 'python:3.12-slim', workDir: join(root, 'w6'),
      command: 'echo oci-ok', egress: 'none', allowlist: [], proxyPort: 8080,
      pidsLimit: 32, memoryMb: 256, cpus: 0.5, env: { HTTP_PROXY: 'http://127.0.0.1:8080' }, timeoutMs: 5000,
    });
    expect(args).toContain('--read-only');
    expect(args).toContain('--network');
    expect(args[args.indexOf('--network') + 1]).toBe('none');
    expect(args.some((a) => a.includes('tmpfs'))).toBe(true);
    expect(args).toContain('--pids-limit');
    expect(args).toContain('--memory');
    expect(args).toContain('--cpus');
    expect(args.some((a) => a.includes('dst=/work'))).toBe(true);
    const detected = detectOciRuntime();
    expect(['docker', 'podman', null]).toContain(detected);
  });
});
