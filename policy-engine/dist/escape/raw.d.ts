export interface RawEscapeReceipt {
    mode: 'raw';
    compilerBypassed: true;
    bytesIn: number;
    bytesOut: number;
    deltaBytes: number;
    sha256In: string;
    sha256Out: string;
}
export interface RawEscapeResult {
    systemPrompt: '';
    userPrompt: string;
    prefill: undefined;
    warnings: [];
    droppedDirectives: [];
    usedTokens: 0;
    budget: number;
    delta: {
        mode: 'raw';
        bytesIn: number;
        bytesOut: number;
        deltaBytes: number;
        compilerBypassed: true;
        usedTokens: 0;
        budget: number;
    };
    receipt: RawEscapeReceipt;
    log: string;
}
export declare function rawEscape(userPrompt: string, budget?: number): RawEscapeResult;
