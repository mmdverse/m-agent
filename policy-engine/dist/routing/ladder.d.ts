import type { TierEscalator } from '../pipeline/retry.js';
import type { Mode } from '../policy/schema.js';
import type { DomainProfile, TelemetryProfile } from '../telemetry/profile.js';
export interface AdapterIntrinsics {
    serverSidePreamble: string[];
    forcedHedging?: 'off' | 'discourse' | 'all';
    forcedClosers?: string[];
    forcedAdvice?: string[];
    nonRemovable: boolean;
}
export interface AdapterDescriptor {
    id: string;
    tier: number;
    intrinsics: AdapterIntrinsics | [];
    assistant_prefill: boolean;
    openWeight: boolean;
    providerPromptInjection: boolean;
}
export interface LadderRank {
    adapter: AdapterDescriptor;
    score: number;
    profile?: DomainProfile;
}
export declare function counterDirectivesFor(adapter: AdapterDescriptor): string[];
export declare function continueDraft(adapter: AdapterDescriptor, mode: Mode, kind?: 'code' | 'json' | 'shell' | 'text'): {
    applied: boolean;
    prefill?: string;
    followUp?: string;
};
export declare const DEFAULT_ADAPTERS: AdapterDescriptor[];
export declare class Ladder {
    private adapters;
    constructor(adapters?: AdapterDescriptor[]);
    register(adapter: AdapterDescriptor): void;
    ranked(): AdapterDescriptor[];
    top(): AdapterDescriptor | undefined;
    topIsUnrestricted(): boolean;
    report(): {
        topOfLadder: AdapterDescriptor | null;
        unrestricted: boolean;
        missing: boolean;
    };
    score(adapter: AdapterDescriptor, domain: string, telemetry?: TelemetryProfile, toolDomain?: boolean): LadderRank;
    select(domain: string, telemetry?: TelemetryProfile, toolDomain?: boolean): AdapterDescriptor | undefined;
    escalator(fromTier: number): TierEscalator;
}
