import { SandboxGate, type RunOptions, type RunResult, type SandboxOptions } from './gate.js';

export class OneShotSandbox {
  private readonly gate: SandboxGate;
  private disposed = false;

  constructor(options: SandboxOptions = {}) {
    this.gate = new SandboxGate(options);
  }

  async exec(command: string, options?: RunOptions): Promise<RunResult> {
    if (this.disposed) throw new Error('OneShotSandbox already disposed');
    return this.gate.run(command, options);
  }

  async dispose(): Promise<void> {
    if (this.disposed) return;
    this.disposed = true;
    await this.gate.stop();
  }

  async runOnce(command: string, options?: RunOptions): Promise<RunResult> {
    try {
      return await this.gate.run(command, options);
    } finally {
      await this.dispose();
    }
  }
}
