/**
 * Telegram-style hold-to-talk dictation.
 *
 * Capture: getUserMedia → AudioContext @16 kHz → AudioWorklet (`pcm-tap`) →
 * 64 ms i16 frames → WebSocket `/ws/dictate` (binary). The backend relays each
 * frame into the resident `transcribe-stream` child and streams back one JSON
 * line per frame:
 *
 *   {"committed":"جمله‌های بسته.","partial":"جمله باز…","final":false}
 *   {"committed":"","partial":"","final":false,"reset":true}   ← op=reset ack
 *
 * Press lifecycle (matches the Telegram voice-note UX):
 *   begin()   — open ws (once, resident child), reset its session, mic on
 *   liveText  — `committed + partial`, grows word-by-word while talking
 *   end()     — mic off instantly, flush ack = frozen text for the draft
 *   cancel()  — discard (slide-to-cancel / Escape), child killed server-side
 *
 * The WS and the 40 MB-resident child survive between presses: only the first
 * press of a browser session pays the model-load cost.
 */

export interface DictationLine {
  committed?: string;
  partial?: string;
  final?: boolean;
  reset?: boolean;
  cancelled?: boolean;
  error?: string;
  detail?: string;
  words?: number;
  seconds?: number;
}

export type OutboxItem = { kind: 'bin'; data: ArrayBuffer } | { kind: 'op'; json: string };

/** How dictated text joins the surrounding draft (cursor-aware). */
export function composeDictated(before: string, after: string, dictated: string): string {
  const sep = (l: string, r: string) =>
    !l || !r || /\s$/.test(l) || /^\s/.test(r) ? '' : ' ';
  if (!dictated) return before + after;
  return before + sep(before, dictated) + dictated + sep(dictated, after) + after;
}

export const WORKLET_SRC = `
class PcmTap extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Int16Array(1024);   // 64ms @16kHz per WS frame
    this.n = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) {
      for (let i = 0; i < ch.length; i++) {
        let v = ch[i];
        if (v > 1) v = 1; else if (v < -1) v = -1;
        this.buf[this.n++] = v < 0 ? v * 0x8000 : v * 0x7fff;
        if (this.n === this.buf.length) {
          const out = this.buf.slice();
          this.port.postMessage(out.buffer, [out.buffer]);
          this.n = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('pcm-tap', PcmTap);
`;

export const FLUSH_ACK_TIMEOUT_MS = 600;

export class DictationSession {
  /** Final text of the current/last press: committed + partial joined. */
  liveText = '';
  active = false;
  onLive: ((text: string) => void) | null = null;
  onWsDead: ((detail: string) => void) | null = null;

  private ws: WebSocket | null = null;
  private connecting: Promise<void> | null = null;
  private outbox: OutboxItem[] = [];
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private node: AudioWorkletNode | null = null;
  private beginPromise: Promise<MediaStream> | null = null;
  private awaitingReset = false;
  private waiter: ((line: DictationLine | null) => void) | null = null;
  private waitTimer: ReturnType<typeof setTimeout> | null = null;

  // ---- wire ---------------------------------------------------------------

  private wsUrl(): string {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${proto}//${location.host}/ws/dictate`;
  }

  private ensureWs(): Promise<void> {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) return Promise.resolve();
    if (this.connecting) return this.connecting;
    this.connecting = new Promise<void>((resolve, reject) => {
      let ws: WebSocket;
      try {
        ws = new WebSocket(this.wsUrl());
      } catch (e) {
        this.connecting = null;
        reject(e);
        return;
      }
      ws.binaryType = 'arraybuffer';
      this.ws = ws;
      const giveUp = setTimeout(() => {
        if (this.connecting) {
          this.connecting = null;
          try { ws.close(); } catch { /* ignore */ }
          reject(new Error('dictate: connect timeout'));
        }
      }, 8000);
      ws.onopen = () => {
        clearTimeout(giveUp);
        this.connecting = null;
        const box = this.outbox;
        this.outbox = [];
        for (const item of box) this.rawSend(item);
        resolve();
      };
      ws.onmessage = ev => {
        if (typeof ev.data !== 'string') return;
        let line: DictationLine;
        try { line = JSON.parse(ev.data); } catch { return; }
        this.handleLine(line);
      };
      ws.onclose = () => {
        clearTimeout(giveUp);
        this.connecting = null;
        this.ws = null;
        if (this.waiter) { this.settleWaiter(null); }
        if (this.active) this.onWsDead?.('stt connection closed');
      };
    });
    return this.connecting;
  }

  private handleLine(line: DictationLine): void {
    if (line.error) {
      this.onWsDead?.(line.detail || line.error);
      return;
    }
    if (line.cancelled) {
      this.settleWaiter(line);
      return;
    }
    if (line.reset) {
      this.awaitingReset = false;
      if (this.active) { this.liveText = ''; this.onLive?.(''); }
      this.settleWaiter(line);
      return;
    }
    if (this.awaitingReset) return;    // stale tail of the previous press
    const committed = line.committed ?? '';
    const partial = line.partial ?? '';
    const next = committed && partial ? `${committed} ${partial}` : committed + partial;
    if (next !== this.liveText) {
      this.liveText = next;
      this.onLive?.(next);
    }
    this.settleWaiter(line);
  }

  private settleWaiter(line: DictationLine | null): void {
    if (!this.waiter) return;
    const w = this.waiter;
    if (this.waitTimer) { clearTimeout(this.waitTimer); this.waitTimer = null; }
    this.waiter = null;
    w(line);
  }

  private rawSend(item: OutboxItem): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      this.outbox.push(item);
      return;
    }
    if (item.kind === 'bin') this.ws.send(item.data);
    else this.ws.send(item.json);
  }

  /** Send an op and wait for the next line from the child (null on timeout/dead). */
  private opAndWait(json: string, timeoutMs: number): Promise<DictationLine | null> {
    return new Promise(resolve => {
      this.waiter = line => resolve(line);
      this.waitTimer = setTimeout(() => this.settleWaiter(null), timeoutMs);
      this.rawSend({ kind: 'op', json });
    });
  }

  // ---- press lifecycle ----------------------------------------------------

  /** Start a press: ws (resident child) + fresh session + mic. Idempotent per press. */
  begin(): Promise<MediaStream> {
    if (this.beginPromise) return this.beginPromise;
    this.active = true;
    this.awaitingReset = true;
    const p = (async () => {
      await this.ensureWs();
      this.rawSend({ kind: 'op', json: JSON.stringify({ op: 'reset' }) });
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (!this.active) {
        stream.getTracks().forEach(t => t.stop());
        throw new DOMException('dictation aborted', 'AbortError');
      }
      await this.startAudio(stream);
      return stream;
    })().catch(err => {
      this.beginPromise = null;
      this.active = false;
      this.stopAudio();
      throw err;
    });
    this.beginPromise = p;
    return p;
  }

  /** Release: mic off instantly, then the child's flush ack freezes the text. */
  async end(): Promise<string> {
    if (!this.active && !this.beginPromise) return this.liveText;
    this.active = false;
    this.beginPromise = null;
    this.stopAudio();
    await this.opAndWait(JSON.stringify({ op: 'end' }), FLUSH_ACK_TIMEOUT_MS);
    return this.liveText;
  }

  /** Slide-to-cancel / Escape: discard everything of this press. */
  async cancel(): Promise<void> {
    this.active = false;
    this.awaitingReset = false;
    this.beginPromise = null;
    this.liveText = '';
    this.onLive?.('');
    this.stopAudio();
    await this.opAndWait(JSON.stringify({ op: 'cancel' }), FLUSH_ACK_TIMEOUT_MS);
  }

  /** Close the wire; the backend kills its child on socket close. */
  dispose(): void {
    this.active = false;
    this.stopAudio();
    this.settleWaiter(null);
    if (this.ws) {
      try { this.ws.close(); } catch { /* ignore */ }
      this.ws = null;
    }
  }

  // ---- audio --------------------------------------------------------------

  private async startAudio(stream: MediaStream): Promise<void> {
    this.stream = stream;
    const ctx = new AudioContext({ sampleRate: 16000 });
    if (ctx.sampleRate !== 16000) {
      await ctx.close().catch(() => undefined);
      throw new Error('browser refused 16 kHz capture');
    }
    const url = URL.createObjectURL(new Blob([WORKLET_SRC], { type: 'application/javascript' }));
    try {
      await ctx.audioWorklet.addModule(url);
    } finally {
      URL.revokeObjectURL(url);
    }
    const node = new AudioWorkletNode(ctx, 'pcm-tap', { numberOfOutputs: 0 });
    node.port.onmessage = e => this.rawSend({ kind: 'bin', data: e.data as ArrayBuffer });
    ctx.createMediaStreamSource(stream).connect(node);
    this.ctx = ctx;
    this.node = node;
  }

  private stopAudio(): void {
    if (this.node) { try { this.node.disconnect(); } catch { /* ignore */ } this.node = null; }
    if (this.ctx) { void this.ctx.close().catch(() => undefined); this.ctx = null; }
    if (this.stream) {
      this.stream.getTracks().forEach(t => t.stop());
      this.stream = null;
    }
  }
}
