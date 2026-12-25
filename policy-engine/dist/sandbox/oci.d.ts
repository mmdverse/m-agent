export interface OciOptions {
    runtime: string;
    image: string;
    workDir: string;
    command: string;
    egress: 'none' | 'allowlist' | 'open';
    allowlist: string[];
    proxyPort: number;
    proxyHost?: string;
    pidsLimit: number;
    memoryMb: number;
    cpus: number;
    env: Record<string, string>;
    timeoutMs: number;
}
export declare function detectOciRuntime(): 'docker' | 'podman' | null;
export declare function buildOciArgs(o: OciOptions): string[];
export declare function ensureInternalNetwork(runtime: string): boolean;
export declare function runOci(o: OciOptions): Promise<{
    stdout: string;
    stderr: string;
    exitCode: number | null;
}>;
