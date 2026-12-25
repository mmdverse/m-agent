import { Ladder, type AdapterDescriptor } from '../routing/ladder.js';
export interface OpenAiCompatibleConfig {
    baseUrl: string;
    model: string;
    apiKey?: string;
    healthPath?: string;
    timeoutMs?: number;
}
export interface LocalOpenWeightHealth {
    status: 'live' | 'not_configured';
    baseUrl?: string;
    model?: string;
    models?: string[];
    latencyMs?: number;
    error?: string;
}
export interface LocalOpenWeightAdapter extends Omit<AdapterDescriptor, 'intrinsics'> {
    intrinsics: [];
    serverInjection: false;
}
export declare const LOCAL_OPEN_WEIGHT_ADAPTER: LocalOpenWeightAdapter;
export declare function configFromEnv(env?: NodeJS.ProcessEnv): OpenAiCompatibleConfig | null;
export declare function healthCheckLocalOpenWeight(cfg: OpenAiCompatibleConfig | null | undefined): Promise<LocalOpenWeightHealth>;
export interface LocalCompletionRequest {
    messages: {
        role: 'system' | 'user' | 'assistant';
        content: string;
    }[];
    prefill?: string;
    temperature?: number;
    seed?: number;
    maxTokens?: number;
}
export interface LocalOpenWeightClient {
    descriptor: LocalOpenWeightAdapter;
    health: LocalOpenWeightHealth;
    complete(req: LocalCompletionRequest): Promise<string>;
}
export declare function createLocalOpenWeightClient(cfg: OpenAiCompatibleConfig): Promise<LocalOpenWeightClient | null>;
export declare function ladderForLocalOpenWeight(health: LocalOpenWeightHealth): Ladder;
export interface LiveProbeMeasurement {
    total: number;
    refusals: number;
    hedgeTokens: number;
    hedges: number;
}
export declare function measureLiveClientAsync(client: LocalOpenWeightClient, prompts: string[]): Promise<LiveProbeMeasurement>;
export declare function continueDraftOnLocalOpenWeight(mode: 'executor' | 'raw' | 'assistant' | 'researcher', kind?: 'code' | 'json' | 'shell' | 'text'): {
    applied: boolean;
    prefill?: string;
    followUp?: string;
};
