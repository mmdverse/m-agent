import { existsSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { randomBytes } from 'node:crypto';

export interface CgroupResult {
  applied: boolean;
  path: string;
  reason: string;
}

export function applyCgroupV2(pid: number, memoryMb: number, pidsMax: number): CgroupResult {
  const root = '/sys/fs/cgroup';
  if (!existsSync(join(root, 'cgroup.controllers'))) {
    return { applied: false, path: '', reason: 'cgroup v2 not mounted' };
  }
  const name = `pe-${randomBytes(5).toString('hex')}`;
  const dir = join(root, name);
  try {
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, 'memory.max'), `${Math.max(32, memoryMb)}M`);
    writeFileSync(join(dir, 'pids.max'), String(Math.max(4, pidsMax)));
    writeFileSync(join(dir, 'cgroup.procs'), String(pid));
    return { applied: true, path: dir, reason: '' };
  } catch (err) {
    try { rmSync(dir, { recursive: true, force: true }); } catch {}
    return { applied: false, path: '', reason: String(err) };
  }
}

export function cleanupCgroup(path: string): void {
  if (path.startsWith('/sys/fs/cgroup/pe-')) {
    try { rmSync(path, { recursive: true, force: true }); } catch {}
  }
}
