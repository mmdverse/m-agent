"""Fully local Persian + English voice engine for m-agent (Termux / ARM64).

Pipeline: PulseAudio PCM16 frames -> Silero VAD -> Whisper tiny (auto FA/EN/mixed)
or NeMo CTC (fast FA / streaming) -> m-agent Conversation/Memory/brain ->
Piper VITS TTS (persona + tone) -> chunked playback with word-level orb levels
and instant barge-in. No API/cloud/network audio calls anywhere.
"""
from __future__ import annotations
import array, json, math, re, threading, time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import sherpa_onnx as sonnx

from .audio import Microphone, Speaker, SAMPLE_RATE
from .config import load_config, load_lexicon
from .models import is_installed, model_dir, model_paths, onnx_path
from .text import detect_language, detect_tone, normalize_for_tts, split_sentences


@dataclass
class VoiceEvent:
    kind: str  # listening|partial|final|tone|speaking|level|interrupted|error|state
    text: str = ""
    level: float = 0.0
    data: dict[str, Any] = field(default_factory=dict)


class VoiceEngine:
    def __init__(self, config: dict | None = None, lexicon: dict | None = None,
                 on_event: Callable[[VoiceEvent], None] | None = None,
                 bridge=None, orb: bool = False):
        self.cfg = config or load_config()
        self.lexicon = lexicon or load_lexicon()
        self.on_event = on_event or (lambda e: None)
        self.bridge = bridge
        self.sr = int(self.cfg.get("sample_rate", SAMPLE_RATE))
        self.threads = int(self.cfg.get("num_threads", 2))
        self._vad = None
        self._asr: dict[str, Any] = {}
        self._tts: dict[str, Any] = {}
        self._phonetizer: dict[str, Any] = {}
        self.mic: Microphone | None = None
        self.speaker = Speaker(self.sr, self.cfg["termux"].get("audio_backend", "auto"))
        self._barge = threading.Event()
        self._mic_buf = bytearray()
        self._utterance = bytearray()
        self._speech_frames = 0
        self._silence_frames = 0
        self._listening = False
        self._browser_pcm = bytearray()
        self._lock = threading.RLock()
        self.persona = self.cfg["tts"].get("default_persona", "amir")
        self.tone = "neutral"
        self.orb_server = None
        if orb:
            from .orb import OrbEventServer
            self.orb_server = OrbEventServer(
                int(self.cfg["bridge"].get("ws_port", 8766)),
                on_command=self._on_orb_command)
            self.orb_server.start()
        if bridge is None and self.cfg["bridge"].get("auto_bridge", False):
            from .bridge import build_bridge
            bridge = build_bridge(self.cfg)
        self.bridge = bridge

    # ---------- emit / lazy local models ----------
    def emit(self, kind: str, **kw) -> None:
        ev = VoiceEvent(kind, **kw)
        self.on_event(ev)
        if self.orb_server:
            self.orb_server.emit(ev)

    def _on_orb_command(self, cmd: dict) -> None:
        """Handle commands from the chat-box mic button over loopback WS."""
        action = cmd.get("cmd")
        if action == "dictate":
            try:
                self.start_listening()
                text = self.wait_for_utterance(
                    timeout=float(self.cfg["termux"].get("record_timeout_seconds", 12)))
            except Exception as exc:  # noqa: BLE001
                self.emit("error", text=str(exc))
                text = ""
            finally:
                self.stop_listening()
            self.emit("dictation_done", text=text, data={"lang": detect_language(text) if text else ""})
        elif action == "dictate_start":
            # Browser-captured microphone stream (getUserMedia -> local 16kHz PCM).
            # Recognition/TTS stay 100% on-device; no Web Speech API or cloud.
            self._browser_pcm = bytearray()
            self._barge.clear()
            self.emit("listening", text="listening")
        elif action == "pcm":
            import base64
            try:
                chunk = base64.b64decode(cmd.get("data") or "", validate=True)
                if len(self._browser_pcm) < 16_000 * 2 * 20:  # cap 20s
                    self._browser_pcm.extend(chunk)
            except Exception:  # noqa: BLE001
                pass
        elif action == "level":
            self.emit("level", level=float(cmd.get("level") or 0.0))
        elif action == "dictate_end":
            pcm = bytes(self._browser_pcm)
            self._browser_pcm = bytearray()
            try:
                text = self.transcribe_pcm(pcm) if not self._barge.is_set() else ""
            except Exception as exc:  # noqa: BLE001
                self.emit("error", text=str(exc))
                text = ""
            self.emit("listening", text="idle")
            self.emit("dictation_done", text=text,
                      data={"lang": detect_language(text) if text else "", "source": "browser"})
        elif action == "speak":
            text = cmd.get("text") or ""
            if text:
                threading.Thread(target=self.speak, args=(text,), daemon=True).start()
        elif action == "stop":
            self._barge.set()
            self._browser_pcm = bytearray()
            self.speaker.stop()
            self.emit("interrupted", text="stop")

    def vad(self):
        if self._vad is None:
            if not is_installed("vad"):
                raise RuntimeError("VAD model missing; run `magent-voice install`")
            cfg = self.cfg["vad"]
            p = model_dir("vad") / "silero_vad.int8.onnx"
            self._vad = sonnx.VoiceActivityDetector(
                sonnx.VadModelConfig(
                    silero_vad=sonnx.SileroVadModelConfig(
                        model=str(p), threshold=float(cfg.get("threshold", 0.5)),
                        min_speech_duration=float(cfg.get("min_speech_duration_ms", 180)) / 1000,
                        min_silence_duration=float(cfg.get("min_silence_duration_ms", 620)) / 1000,
                        window_size=int(cfg.get("window_size_ms", 32)) * self.sr // 1000,
                    ),
                    sample_rate=self.sr, num_threads=1, provider="cpu",
                ), buffer_size_in_seconds=30)
        return self._vad

    def recognizer(self, profile: str | None = None):
        name = profile or self.cfg["asr"].get("profile", "auto")
        if name in self._asr:
            return self._asr[name]
        model_id = self.cfg["asr"]["profiles"].get(name, name)
        if not is_installed(model_id):
            raise RuntimeError(f"ASR model '{model_id}' missing; run `magent-voice install`")
        if model_id == "asr_multi":
            p = model_paths(model_id)
            rec = sonnx.OfflineRecognizer.from_whisper(
                encoder=str(p["tiny-encoder.int8.onnx"]),
                decoder=str(p["tiny-decoder.int8.onnx"]),
                tokens=str(p["tiny-tokens.txt"]),
                num_threads=self.threads,
                language=self.cfg["asr"].get("language", ""),
                task="transcribe")
        elif model_id == "asr_fa_stream":
            d = model_dir(model_id)
            rec = sonnx.OnlineRecognizer.from_nemo_ctc(
                model=str(onnx_path(model_id)), tokens=str(d / "tokens.txt"),
                num_threads=self.threads)
        else:
            d = model_dir(model_id)
            rec = sonnx.OfflineRecognizer.from_nemo_ctc(
                model=str(onnx_path(model_id)), tokens=str(d / "tokens.txt"),
                num_threads=self.threads)
        self._asr[name] = (rec, model_id)
        return self._asr[name]

    def tts_engine(self, model_id: str):
        """Load a local Piper VITS voice via sherpa-onnx (Termux-safe) or piper-tts."""
        if model_id in self._tts:
            return self._tts[model_id]
        if not is_installed(model_id):
            raise RuntimeError(f"TTS model '{model_id}' missing; run `magent-voice install`")
        model = onnx_path(model_id)
        d = model.parent
        # sherpa-onnx 2.0.4 renders Piper VITS from phoneme_codepoints with no
        # espeak-ng frontend needed -> works with Termux's Android arm64 wheel.
        cfg = sonnx.OfflineTtsConfig(
            model=sonnx.OfflineTtsModelConfig(
                vits=sonnx.OfflineTtsVitsModelConfig(
                    model=str(model), tokens=str(d / "tokens.txt"),
                    data_dir=str(d / "espeak-ng-data")),
                num_threads=self.threads, provider="cpu"),
            max_num_sentences=1)
        tts = sonnx.OfflineTts(cfg)
        self._tts[model_id] = ("sherpa", tts, str(model))
        return self._tts[model_id]

    def _phonemes(self, text: str, model_path: str, lang: str) -> list[list[str]]:
        """Local espeak-ng phonemization (piper-tts bundled data, or Termux espeak-ng)."""
        try:
            from piper.voice import PiperVoice
            if model_path not in self._phonetizer:
                voice = PiperVoice.load(model_path)
                voice.use_tashkeel = False
                self._phonetizer[model_path] = voice
            return self._phonetizer[model_path].phonemize(text)
        except Exception:  # noqa: BLE001 — Termux without piper-tts wheel
            import shutil, subprocess
            espeak = shutil.which("espeak-ng") or shutil.which("espeak")
            if not espeak:
                raise RuntimeError("No local phonemizer: install `piper-tts` or Termux `espeak-ng`")
            out = subprocess.run([espeak, "-x", "-q", "-v", "fa" if lang == "fa" else "en-us", text],
                                 capture_output=True, text=True, check=True).stdout.strip()
            phonemes = [t for t in out.replace("_", "").split() if t and t not in "()"]
            return [phonemes]

    # ---------- STT ----------
    def transcribe_pcm(self, pcm: bytes, profile: str | None = None) -> str:
        rec, model_id = self.recognizer(profile)
        samples = np.frombuffer(pcm[:len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32) / 32768.0
        if len(samples) < self.sr // 5:
            return ""
        if isinstance(rec, sonnx.OnlineRecognizer):
            st = rec.create_stream()
            step = int(0.2 * self.sr)
            for i in range(0, len(samples), step):
                st.accept_waveform(self.sr, samples[i:i + step])
                rec.decode_stream(st)
            return st.result.text.strip()
        st = rec.create_stream()
        st.accept_waveform(self.sr, samples)
        rec.decode_stream(st)
        return st.result.text.strip()

    def detect_asr_language(self, profile: str | None = None) -> str:
        """Report which ASR profile handles auto FA/EN/mixed."""
        _, model_id = self.recognizer(profile)
        return "multilingual-auto" if model_id == "asr_multi" else "fa-only"

    # ---------- TTS ----------
    def _tone_params(self, persona: str, tone: str | None = None) -> dict:
        p = self.cfg["tts"]["personas"].get(persona, self.cfg["tts"]["personas"]["amir"])
        tname = tone or self.tone or p.get("tone", "neutral")
        prof = self.cfg["tts"].get("tone_profiles", {}).get(tname,
               self.cfg["tts"]["tone_profiles"]["neutral"])
        return {
            "speed": float(p.get("speed", 1.0)) * float(prof["speed"]),
            "pitch": float(p.get("pitch", 1.0)) * float(prof["pitch"]),
            "length_scale": float(prof["length_scale"]),
            "tone_name": tname,
        }

    def _pitch_shift(self, pcm: bytes, factor: float) -> bytes:
        """Lightweight local WSOLA-like resample pitch shift for female persona."""
        if abs(factor - 1.0) < 0.03:
            return pcm
        a = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        # Simple phase-vocoder-free time-stretch + resample approximation:
        # resample by 1/factor then trim/pad preserves length while shifting pitch.
        n = int(len(a) / factor)
        if n < 2:
            return pcm
        b = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
        if len(b) < len(a):
            b = np.pad(b, (0, len(a) - len(b)))
        else:
            b = b[:len(a)]
        return np.clip(b, -32768, 32767).astype("<i2").tobytes()

    def synthesize(self, text: str, persona: str | None = None,
                   tone: str | None = None) -> tuple[bytes, int]:
        """Return (pcm16, sample_rate) for a single text chunk, applying lexicon+tone."""
        p_name = persona or self.persona
        p = self.cfg["tts"]["personas"].get(p_name, self.cfg["tts"]["personas"]["amir"])
        _, engine, model_path = self.tts_engine(p["model"])
        params = self._tone_params(p_name, tone)
        clean = normalize_for_tts(text, self.lexicon, p.get("lang"))
        if not clean:
            return b"", int(engine.sample_rate)
        phones = self._phonemes(clean, model_path, p.get("lang", "fa"))
        codepoints = [[ord(c) for ph in sent for c in ph] for sent in phones]
        codepoints = [cp for cp in codepoints if cp]
        if not codepoints:
            return b"", int(engine.sample_rate)
        gen = sonnx.GenerationConfig()
        gen.phoneme_codepoints = codepoints
        gen.speed = params["speed"]
        gen.silence_scale = 0.2
        audio = engine.generate("", gen)
        if not len(audio.samples):
            return b"", int(engine.sample_rate)
        pcm = (np.clip(np.asarray(audio.samples, dtype=np.float32), -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        if params["pitch"] != 1.0:
            pcm = self._pitch_shift(pcm, params["pitch"])
        return pcm, int(audio.sample_rate)

    def speak(self, text: str, persona: str | None = None,
              tone: str | None = None, stream: bool = True) -> bool:
        """Speak text in sentence chunks so audio starts before the full reply exists.

        Returns True when playback finished, False when interrupted by barge-in.
        """
        self._barge.clear()
        level_ms = int(self.cfg["streaming"].get("level_interval_ms", 45))
        p_name = persona or self.persona
        tname = tone or detect_tone(text)
        self.emit("speaking", text=text, data={"persona": p_name, "tone": tname})
        parts = split_sentences(text) if stream else [text]
        if not parts:
            parts = [text]
        for i, part in enumerate(parts):
            if self._barge.is_set():
                self.emit("interrupted")
                return False
            try:
                pcm, sr = self.synthesize(part, p_name, tname)
            except Exception as exc:  # noqa: BLE001
                self.emit("error", text=str(exc))
                return False
            if not pcm:
                continue
            played = self.speaker.play(
                pcm, sr, on_level=lambda lv: self.emit("level", level=lv),
                level_interval_ms=level_ms)
            if not played or self._barge.is_set():
                self.emit("interrupted")
                return False
        self.emit("level", level=0.0)
        return True

    def speak_stream(self, chunks, persona: str | None = None,
                     tone: str | None = None) -> bool:
        """True streaming: synthesize & play each sentence as soon as it arrives.

        `chunks` is an iterable of text deltas (e.g. from an m-agent reply stream).
        Playback of the first sentence starts while later sentences are still arriving.
        """
        import collections
        buf = ""
        pending: collections.deque[str] = collections.deque()
        exhausted = False
        self._barge.clear()
        p_name = persona or self.persona
        tname = tone or self.tone
        level_ms = int(self.cfg["streaming"].get("level_interval_ms", 45))
        min_chars = int(self.cfg["streaming"].get("max_first_chunk_chars", 90))
        self.emit("speaking", text="", data={"persona": p_name, "tone": tname, "streaming": True})
        it = iter(chunks)
        while not self._barge.is_set():
            if not exhausted:
                try:
                    buf += next(it)
                except StopIteration:
                    exhausted = True
            # Flush complete sentences (FA '.' '؟' '!' or EN '.', '?', '!')
            while True:
                m = re.search(r"[.!?؟،,]", buf)
                if not m:
                    break
                cut = m.end()
                if m.group() in "،," and cut < min_chars:
                    break
                pending.append(buf[:cut].strip())
                buf = buf[cut:]
            # Flush an over-long first fragment so speech begins quickly.
            if not pending and len(buf) >= min_chars:
                pending.append(buf.strip())
                buf = ""
            if pending:
                part = pending.popleft()
                if part:
                    try:
                        pcm, sr = self.synthesize(part, p_name, tname)
                    except Exception as exc:  # noqa: BLE001
                        self.emit("error", text=str(exc))
                        return False
                    if pcm and not self.speaker.play(
                        pcm, sr, on_level=lambda lv: self.emit("level", level=lv),
                        level_interval_ms=level_ms):
                        self.emit("interrupted")
                        return False
            elif exhausted:
                break
        if buf.strip() and not self._barge.is_set():
            try:
                pcm, sr = self.synthesize(buf.strip(), p_name, tname)
                if pcm:
                    self.speaker.play(pcm, sr,
                                      on_level=lambda lv: self.emit("level", level=lv),
                                      level_interval_ms=level_ms)
            except Exception as exc:  # noqa: BLE001
                self.emit("error", text=str(exc))
                return False
        self.emit("level", level=0.0)
        return not self._barge.is_set()

    # ---------- VAD + barge-in ----------
    def _on_mic_chunk(self, data: bytes) -> None:
        if not self._listening:
            return
        # Instant barge-in: any sustained user speech stops current playback.
        if self._barge.is_set() is False and self.speaker._proc and self.speaker._proc.poll() is None:
            self._barge.set()
            self.speaker.stop()
            self.emit("interrupted", text="barge-in")
        self._mic_buf.extend(data)
        frame = int(self.cfg["vad"].get("window_size_ms", 32)) * self.sr // 1000 * 2
        while len(self._mic_buf) >= frame:
            block = bytes(self._mic_buf[:frame])
            del self._mic_buf[:frame]
            self.vad().accept_waveform(self.sr, np.frombuffer(block, dtype="<i2").astype(np.float32) / 32768.0)
            while self.vad().is_speech():
                seg = self.vad().front_speech()
                self.vad().pop_front_speech()
                self._utterance.extend(seg.samples.tobytes())
                self.emit("partial", text=f"{len(self._utterance) // 2 / self.sr:.1f}s speech")

    def start_listening(self, backend: str | None = None) -> None:
        """Begin local VAD + microphone capture for hands-free / barge-in mode."""
        self.stop_listening()
        self._listening = True
        self._utterance.clear()
        self._mic_buf.clear()
        self.emit("listening", text="listening")
        mcfg = self.cfg["termux"]
        self.mic = Microphone(self._on_mic_chunk, self.sr,
                              backend or mcfg.get("audio_backend", "auto"),
                              mcfg.get("pulseaudio_source", "module-sles-source"))
        self.mic.start()
        if self.mic.error:
            self._listening = False
            self.emit("error", text=self.mic.error)

    def stop_listening(self) -> None:
        self._listening = False
        if self.mic:
            self.mic.stop()
            self.mic = None
        self.emit("listening", text="idle")

    def wait_for_utterance(self, timeout: float = 15.0) -> str:
        """Block until VAD detects end-of-speech, then return local STT text."""
        deadline = time.monotonic() + timeout
        quiet_since = None
        silence_s = float(self.cfg["vad"].get("min_silence_duration_ms", 620)) / 1000
        while time.monotonic() < deadline and self._listening:
            time.sleep(0.08)
            if len(self._utterance) > self.sr:
                if quiet_since is None:
                    quiet_since = time.monotonic()
                elif time.monotonic() - quiet_since >= silence_s:
                    break
            else:
                quiet_since = None
        pcm = bytes(self._utterance)
        self._utterance.clear()
        if not pcm:
            return ""
        return self.transcribe_pcm(pcm)

    # ---------- one-turn conversation ----------
    def turn(self, text: str | None = None, persona: str | None = None,
             model_reply: str | None = None) -> str:
        """Process one local voice turn; `model_reply` can be supplied by m-agent bridge."""
        if text is None:
            if not self._listening:
                self.start_listening()
            text = self.wait_for_utterance()
        if not text or not text.strip():
            return ""
        lang = detect_language(text)
        tone = detect_tone(text)
        self.emit("final", text=text, data={"lang": lang, "tone": tone})
        self.emit("tone", text=tone, data={"detected_from": "user"})
        reply = model_reply
        if reply is None and self.bridge is not None:
            try:
                reply = self.bridge(text, lang=lang, tone=tone)
            except Exception as exc:  # noqa: BLE001
                self.emit("error", text=f"bridge: {exc}")
                reply = None
        if not reply:
            reply = ("متأسفم، فعلاً پاسخی در دسترس نیست." if lang == "fa"
                     else "Sorry, no reply is available right now.")
        if isinstance(reply, str):
            self.speak(reply, persona=persona, tone=tone)
            return reply
        # Streaming reply iterator: audio begins before the reply is complete.
        self.speak_stream(reply, persona=persona, tone=tone)
        return ""


def build_default_engine(on_event=None, bridge=None) -> VoiceEngine:
    return VoiceEngine(on_event=on_event, bridge=bridge)


__all__ = ["VoiceEngine", "VoiceEvent", "build_default_engine"]
