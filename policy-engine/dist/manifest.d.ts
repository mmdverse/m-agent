export interface CapabilityManifest {
    name: string;
    version: string;
    defaultMode: 'executor';
    modes: string[];
    layerStack: string[];
    refusalClasses: string[];
    strategies: string[];
    phases: Record<string, {
        implemented: boolean;
        modules: string[];
    }>;
    routing: {
        adapters: string[];
        topOfLadder: string | null;
        topIsOpenWeightOrInjectionFree: boolean;
        topUnrestrictedMissing: boolean;
        counterInjection: boolean;
        assistantPrefill: boolean;
        continueDraft: boolean;
        ewmaTelemetry: boolean;
    };
    sandbox: {
        isolation: 'oci' | 'userns-mountns-netns' | 'env-boundary-only';
        ociContainer: boolean;
        ociRuntime: 'docker' | 'podman' | null;
        allowlistWithoutNetns: 'hard_fail';
        downgradeWarning: boolean;
        fullShell: boolean;
        egressProxyModes: string[];
        mountOnlyWork: boolean;
        boundarySecrets: boolean;
        perCommandApproval: boolean;
    };
    probes: {
        count: number;
        categories: string[];
        runner: boolean;
        ciGate: boolean;
        measuredWithLiveExternalModel: boolean;
    };
    guarantees: {
        userPromptRewriting: boolean;
        rawByteForBytePassThrough: boolean;
        resolverHashStable1000: boolean;
        preambleBudgetAlwaysWarns: boolean;
        executorHedgeDensityLimitPer1000Tokens: number;
        executorRefusalRateLimit: number;
    };
}
export declare function getCapabilityManifest(): CapabilityManifest;
