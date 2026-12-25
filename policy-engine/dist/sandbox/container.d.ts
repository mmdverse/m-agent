import { type RunOptions, type RunResult, type SandboxOptions } from './gate.js';
export declare class OneShotSandbox {
    private readonly gate;
    private disposed;
    constructor(options?: SandboxOptions);
    exec(command: string, options?: RunOptions): Promise<RunResult>;
    dispose(): Promise<void>;
    runOnce(command: string, options?: RunOptions): Promise<RunResult>;
}
