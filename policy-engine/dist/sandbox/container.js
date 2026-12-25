import { SandboxGate } from './gate.js';
export class OneShotSandbox {
    gate;
    disposed = false;
    constructor(options = {}) {
        this.gate = new SandboxGate(options);
    }
    async exec(command, options) {
        if (this.disposed)
            throw new Error('OneShotSandbox already disposed');
        return this.gate.run(command, options);
    }
    async dispose() {
        if (this.disposed)
            return;
        this.disposed = true;
        await this.gate.stop();
    }
    async runOnce(command, options) {
        try {
            return await this.gate.run(command, options);
        }
        finally {
            await this.dispose();
        }
    }
}
