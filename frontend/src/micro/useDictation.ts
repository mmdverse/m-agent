/**
 * React binding for the hold-to-talk dictation session (`dictate.ts`).
 *
 * The VoicePill drives the lifecycle: onStart → begin() (returns the mic
 * stream for the pill's waveform), onStop → finish()/abort() by stop reason.
 * `liveText` grows word-by-word while the user talks; the prompt box composes
 * it into the draft cursor-anchored (see composeDictated).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { DictationSession, composeDictated } from './dictate';

export type DictationPhase = 'idle' | 'starting' | 'live' | 'error';

export interface UseDictation {
  /** Grows live while talking: `committed + partial` of the current press. */
  liveText: string;
  phase: DictationPhase;
  error: string | null;
  /** VoicePill.getMediaStream / onStart handler — starts or returns the press. */
  begin: () => Promise<MediaStream>;
  /** VoicePill release: freezes text (flush ack) and returns it. */
  finish: () => Promise<string>;
  /** Slide-to-cancel / Escape / mic-denied: discard the press. */
  abort: () => Promise<void>;
  /** Release handler for the pill's onStop: routes by reason. */
  onStop: (info: { reason: string; duration: number }) => Promise<string>;
}

export function useDictation(lang = 'fa'): UseDictation {
  const langRef = useRef(lang);
  langRef.current = lang;
  const sessionRef = useRef<DictationSession | null>(null);
  const [liveText, setLiveText] = useState('');
  const [phase, setPhase] = useState<DictationPhase>('idle');
  const [error, setError] = useState<string | null>(null);

  const session = useCallback((): DictationSession => {
    if (!sessionRef.current) {
      const s = new DictationSession();
      s.onLive = (text: string) => setLiveText(text);
      s.onWsDead = (detail: string) => {
        setError(detail);
        setPhase(prev => (prev === 'live' || prev === 'starting' ? 'error' : prev));
      };
      sessionRef.current = s;
    }
    return sessionRef.current;
  }, []);

  useEffect(() => () => {
    sessionRef.current?.dispose();
    sessionRef.current = null;
  }, []);

  const begin = useCallback((): Promise<MediaStream> => {
    const s = session();
    setError(null);
    setLiveText('');
    setPhase('starting');
    return s.begin().then(stream => {
      setPhase('live');
      return stream;
    }).catch(err => {
      setPhase('error');
      setError(err?.message || 'microphone unavailable');
      throw err;
    });
  }, [session]);

  const finish = useCallback((): Promise<string> => {
    const s = session();
    return s.end().then(text => {
      setPhase('idle');
      setLiveText('');
      return text;
    });
  }, [session]);

  const abort = useCallback((): Promise<void> => {
    const s = session();
    return s.cancel().then(() => {
      setPhase('idle');
      setLiveText('');
      setError(null);
    });
  }, [session]);

  const onStop = useCallback(({ reason }: { reason: string; duration: number }): Promise<string> => {
    if (reason === 'cancel' || reason === 'escape' || reason === 'mic-denied'
        || reason === 'unmount' || reason === 'disabled') {
      return abort().then(() => '');
    }
    return finish();
  }, [abort, finish]);

  return { liveText, phase, error, begin, finish, abort, onStop };
}

export { composeDictated };
