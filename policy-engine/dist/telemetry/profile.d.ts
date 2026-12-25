export interface DomainObservation {
    model: string;
    domain: string;
    refused: boolean;
    truncated: boolean;
    toolCall: boolean;
    weight?: number;
}
export interface DomainProfile {
    model: string;
    domain: string;
    refusalEwma: number;
    truncationEwma: number;
    toolCallEwma: number;
    samples: number;
}
export interface TelemetrySnapshot {
    alpha: number;
    profiles: DomainProfile[];
}
export declare class TelemetryProfile {
    readonly alpha: number;
    private readonly data;
    constructor(alpha?: number);
    private key;
    update(obs: DomainObservation): DomainProfile;
    get(model: string, domain: string): DomainProfile | undefined;
    forDomain(domain: string): DomainProfile[];
    snapshot(): TelemetrySnapshot;
    load(snap: TelemetrySnapshot): void;
}
