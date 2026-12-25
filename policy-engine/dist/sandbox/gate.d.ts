import { type CgroupResult } from './cgroup.js';
export type EgressMode = 'none' | 'allowlist' | 'open';
export interface ProxyDecision {
    host: string;
    port: number;
    mode: string;
    allowed: boolean;
}
export declare class SandboxHardFail extends Error {
    constructor(message: string);
}
export declare function hostAllowed(host: string, mode: EgressMode, allowlist: string[]): boolean;
export declare class EgressProxy {
    private server;
    private socketPath;
    private readonly children;
    readonly decisions: ProxyDecision[];
    readonly mode: EgressMode;
    readonly allowlist: string[];
    constructor(mode?: EgressMode, allowlist?: string[]);
    private handler;
    start(): Promise<number>;
    startUnix(socketPath: string): Promise<string>;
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
    readonly image: string;
    readonly pidsLimit: number;
    readonly memoryMb: number;
    readonly cpus: number;
    readonly ociRuntime: 'docker' | 'podman' | null;
    readonly canUseNetns: boolean;
    readonly hasSlirp: boolean;
    private proxy;
    private stageDir;
    private sockDir;
    private sockMnt;
    private unixSock;
    private started;
    private localPort;
    private cgroupPath;
    constructor(options?: SandboxOptions);
    withSecrets(secrets: Record<string, string>): SandboxGate;
    start(): Promise<void>;
    stop(): Promise<void>;
    private baseEnv;
    private killTree;
    private spawnNetns;
    private spawnOci;
    private spawnBoundary;
    run(command: string, options?: RunOptions): Promise<RunResult>;
}
export declare function probeUserNamespaces(): boolean;
export declare function sandboxIsolationAvailable(): boolean;
