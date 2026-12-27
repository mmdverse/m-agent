import { healthCheckLocalOpenWeight, type LiveProbeMeasurement, type OpenAiCompatibleConfig } from './adapter/localOpenWeight.js';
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
    localOpenWeight: {
        status: 'live' | 'not_configured';
        adapterId: 'local-open-weight';
        intrinsics: [];
        serverInjection: false;
        assistantPrefill: boolean;
        continueDraft: boolean;
        model?: string;
        baseUrl?: string;
        measuredWithLiveExternalModel: boolean;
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
        localOnlyCliAdapter: boolean;
        fallbackRawVisible: boolean;
    };
}
export interface ManifestOptions {
    localOpenWeight?: OpenAiCompatibleConfig | null;
    localHealth?: Awaited<ReturnType<typeof healthCheckLocalOpenWeight>>;
    liveProbeMeasurement?: LiveProbeMeasurement;
}
export declare function getCapabilityManifestAsync(options?: ManifestOptions): Promise<CapabilityManifest>;
export declare function getCapabilityManifest(): CapabilityManifest;
