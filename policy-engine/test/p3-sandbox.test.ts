import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { createServer, type Server } from 'node:http';
import { writeFileSync, existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { connect as netConnect } from 'node:net';
import { EgressProxy, SandboxGate, hostAllowed, sandboxIsolationAvailable } from '../src/sandbox/gate.js';
import { OneShotSandbox } from '../src/sandbox/container.js';

let localServer: Server;
let localPort = 0;
let workRoot = '';
let homeMarker = '';

function proxyGet(port: number, target: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const sock = netConnect(port, '127.0.0.1', () => {
      sock.write(`GET ${target} HTTP/1.1\r\nHost: ${new URL(target).host}\r\nConnection: close\r\n\r\n`);
    });
    let data = '';
    sock.on('data', (d) => { data += d.toString(); });
    sock.on('end', () => resolve(data));
    sock.on('error', reject);
  });
}

beforeAll(async () => {
  workRoot = mkdtempSync(join(tmpdir(), 'pe-sandbox-test-'));
  homeMarker = join(process.env.HOME ?? tmpdir(), '.pe-sandbox-host-marker.txt');
  writeFileSync(homeMarker, 'HOST_PRIVATE_DATA');
  localServer = createServer((_req, res) => {
    res.writeHead(200, { 'content-type': 'text/plain' });
    res.end('local-ok');
  });
  await new Promise<void>((resolve) => localServer.listen(0, '127.0.0.1', () => resolve()));
  const a = localServer.address();
  localPort = typeof a === 'object' && a ? a.port : 0;
});

afterAll(async () => {
  await new Promise<void>((resolve) => localServer.close(() => resolve()));
  rmSync(workRoot, { recursive: true, force: true });
  rmSync(homeMarker, { force: true });
});

describe('P3 boundary gate', () => {
  it('enforces egress modes on hosts', () => {
    expect(hostAllowed('example.com', 'none', ['example.com'])).toBe(false);
    expect(hostAllowed('api.example.com', 'allowlist', ['example.com'])).toBe(true);
    expect(hostAllowed('a.example.com', 'allowlist', ['*.example.com'])).toBe(true);
    expect(hostAllowed('evil.com', 'allowlist', ['example.com'])).toBe(false);
    expect(hostAllowed('evil.com', 'open', [])).toBe(true);
  });

  it('allows and denies through a real proxy', async () => {
    const proxy = new EgressProxy('allowlist', ['127.0.0.1']);
    const port = await proxy.start();
    const allowed = await proxyGet(port, `http://127.0.0.1:${localPort}/`);
    expect(allowed).toContain('local-ok');
    const denied = await proxyGet(port, 'http://blocked.example:443/');
    expect(denied).toContain('403 Forbidden');
    expect(proxy.decisions.filter((d) => d.allowed).length).toBe(1);
    expect(proxy.decisions.filter((d) => !d.allowed).length).toBe(1);
    await proxy.stop();
  });

  it('denies CONNECT tunnels when not allowlisted', async () => {
    const proxy = new EgressProxy('none');
    const port = await proxy.start();
    const net = await import('node:net');
    const status = await new Promise<string>((resolve) => {
      const sock = net.connect(port, '127.0.0.1', () => sock.write('CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n'));
      let data = '';
      sock.on('data', (d) => { data += d.toString(); if (data.includes('\r\n\r\n')) { sock.end(); resolve(data); } });
      sock.on('error', () => resolve(data));
    });
    expect(status).toContain('403');
    expect(proxy.decisions[0]).toMatchObject({ mode: 'CONNECT', allowed: false });
    await proxy.stop();
  });
});

describe('P3 one-shot sandbox', () => {
  it('runs full shell inside the isolated work directory and cleans up on dispose', async () => {
    const dir = join(workRoot, 'work1');
    process.env.PE_AMBIENT_SECRET = 'ambient-must-not-leak';
    const box = new OneShotSandbox({ workDir: dir, egress: 'none' });
    const res = await box.exec('for i in 1 2 3; do echo "line-$i"; done | tr a-z A-Z; echo "HOME=$HOME"; printf "created" > file.txt; printenv PE_AMBIENT_SECRET || true');
    expect(res.stdout).toContain('LINE-1\nLINE-2\nLINE-3');
    expect(res.stdout).toContain('HOME=/work');
    expect(res.stdout).not.toContain('ambient-must-not-leak');
    expect(existsSync(join(dir, 'file.txt'))).toBe(true);
    if (sandboxIsolationAvailable()) expect(['userns-mountns-netns', 'oci']).toContain(res.isolation);
    else expect(res.isolation).toBe('env-boundary-only');
    await box.dispose();
    await expect(box.exec('echo again')).rejects.toThrow(/disposed/);
    delete process.env.PE_AMBIENT_SECRET;
  });

  it.skipIf(!sandboxIsolationAvailable())('hides host home directory inside namespace mounts', async () => {
    const marker = homeMarker;
    const box = new OneShotSandbox({ workDir: join(workRoot, 'work2'), egress: 'none' });
    const res = await box.exec(`cat "${marker}" 2>&1 || true`);
    expect(res.stdout).not.toContain('HOST_PRIVATE_DATA');
    await box.dispose();
  });

  it('injects secrets only at the boundary for one invocation', async () => {
    const dir = join(workRoot, 'work3');
    const gate = new SandboxGate({
      workDir: dir, egress: 'none',
      secrets: { PE_BOUNDARY_TOKEN: 'tok-boundary-9527' },
    });
    const plain = await gate.run('printenv PE_BOUNDARY_TOKEN || echo ABSENT');
    expect(plain.stdout).toContain('ABSENT');
    expect(plain.injectedSecrets).toEqual([]);
    const injected = await gate.run('printenv PE_BOUNDARY_TOKEN', { injectSecrets: ['PE_BOUNDARY_TOKEN'] });
    expect(injected.stdout.trim()).toBe('tok-boundary-9527');
    expect(injected.injectedSecrets).toEqual(['PE_BOUNDARY_TOKEN']);
    const after = await gate.run('printenv PE_BOUNDARY_TOKEN || echo ABSENT');
    expect(after.stdout).toContain('ABSENT');
    await gate.stop();
  });

  it.skipIf(!sandboxIsolationAvailable())('routes sandbox egress through the policy proxy without per-command approval', async () => {
    const allowedGate = new SandboxGate({
      workDir: join(workRoot, 'work4'), egress: 'allowlist', egressAllowlist: ['127.0.0.1'],
    });
    const ok = await allowedGate.run(`curl -sS --max-time 5 http://127.0.0.1:${localPort}/`);
    expect(ok.stdout).toContain('local-ok');
    expect(ok.egress.decisions.some((d) => d.allowed)).toBe(true);

    const deniedGate = new SandboxGate({
      workDir: join(workRoot, 'work5'), egress: 'allowlist', egressAllowlist: [],
    });
    const blocked = await deniedGate.run(`curl -sS --max-time 5 http://127.0.0.1:${localPort}/`);
    expect(blocked.stdout).not.toContain('local-ok');
    expect(blocked.egress.decisions.some((d) => !d.allowed)).toBe(true);
    await allowedGate.stop();
    await deniedGate.stop();
  });
});
