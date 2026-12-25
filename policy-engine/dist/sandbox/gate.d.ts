export type EgressMode = 'none' | 'allowlist' | 'open';
export interface ProxyDecision {
    host: string;
    port: number;
    mode: string;
    allowed: boolean;
}
export declare function hostAllowed(host: string, mode: EgressMode, allowlist: string[]): boolean;
export declare class EgressProxy {
    private server;
    private readonly children;
    readonly decisions: ProxyDecision[];
    readonly mode: EgressMode;
    readonly allowlist: string[];
    constructor(mode?: EgressMode, allowlist?: string[]);
    start(): Promise<number>;
    port(): number;
    stop(): Promise<void>;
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
    egress: {
        mode: EgressMode;
        decisions: ProxyDecision[];
    };
    workDir: string;
    command: string;
}
export declare class SandboxGate {
    readonly workDir: string;
    readonly secrets: Record<string, string>;
    readonly egressMode: EgressMode;
    readonly allowlist: string[];
    readonly envAllowlist: string[];
    readonly timeoutMs: number;
    readonly maxOutputBytes: number;
    useNamespaces: boolean;
    private proxy;
    private stageDir;
    private started;
    constructor(options?: SandboxOptions);
    withSecrets(secrets: Record<string, string>): SandboxGate;
    start(): Promise<void>;
    private proxyPort;
    stop(): Promise<void>;
    private baseEnv;
    private spawnCommand;
    run(command: string, options?: RunOptions): Promise<RunResult>;
}
