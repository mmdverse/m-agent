export interface CgroupResult {
    applied: boolean;
    path: string;
    reason: string;
}
export declare function applyCgroupV2(pid: number, memoryMb: number, pidsMax: number): CgroupResult;
export declare function cleanupCgroup(path: string): void;
