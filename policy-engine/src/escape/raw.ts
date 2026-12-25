import { createHash } from 'node:crypto';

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

function digest(text: string): string {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

export function rawEscape(userPrompt: string, budget = 512): RawEscapeResult {
  const bytesIn = Buffer.byteLength(userPrompt, 'utf8');
  const bytesOut = bytesIn;
  const receipt: RawEscapeReceipt = {
    mode: 'raw',
    compilerBypassed: true,
    bytesIn,
    bytesOut,
    deltaBytes: 0,
    sha256In: digest(userPrompt),
    sha256Out: digest(userPrompt),
  };
  const log = JSON.stringify({ event: 'raw_escape', bytesIn, bytesOut, deltaBytes: 0, compilerBypassed: true });
  return {
    systemPrompt: '',
    userPrompt,
    prefill: undefined,
    warnings: [],
    droppedDirectives: [],
    usedTokens: 0,
    budget,
    delta: { mode: 'raw', bytesIn, bytesOut, deltaBytes: 0, compilerBypassed: true, usedTokens: 0, budget },
    receipt,
    log,
  };
}
