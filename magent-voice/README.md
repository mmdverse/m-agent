# magent-voice

Fully local Persian + English voice engine for **m-agent** on Android/Termux (ARM64).
No external API, no cloud STT/TTS, no voice server, no paid subscription.
After the one-time model install, everything runs offline on the phone.

## Architecture (real measurements, Intel x86_64 sandbox — phone numbers unverified)

| Component | Choice | Local disk | Why over alternatives |
|---|---|---:|---|
| VAD | Silero VAD int8 (ONNX) | 212 KB | Native sherpa-onnx support, tiny RAM, reliable end-of-speech |
| ASR (FA/EN/mixed auto) | Whisper tiny int8 (sherpa-onnx) | ~104 MB | Only local model here that auto-detects FA/EN and code-switches in one utterance; ~0.2-0.25 s per 1.5-2.8 s audio on 2 CPU threads |
| ASR (fast Persian) | Shenava Rizeh-Pizeh v1.0 NeMo CTC int8 | 14 MB | 6.9M params, ~0.07 s per 3 s audio; Persian-only, CC-BY-NC-4.0 |
| ASR (streaming) | Shenava Rizeh-Pizeh v1.0 streaming int8 | 14 MB | Live partial captions |
| TTS (FA) | Piper VITS `fa_IR-amir-medium` int8 | 36 MB | Neural Persian voice, ~0.5 s to synthesize 3.75 s audio; male (all rhasspy `fa_IR` Piper voices are male) |
| TTS (EN) | Piper VITS `en_US-amy-medium` int8 | 36 MB | Natural female EN voice |

Rejected: Vosk (old small Persian model, robotic), Coqui XTTS (needs ~2 GB RAM + GPU, incompatible with Termux limits), Whisper base/small (2-5x RAM/latency), cloud APIs (violates 100% local).

### Known limits (honest)
- sherpa-onnx 2.0.4's VITS frontend cannot phonemize Piper Persian without a lexicon; `magent-voice` passes espeak-ng phoneme codepoints via `GenerationConfig.phoneme_codepoints` to `OfflineTts.generate`, so **sherpa-onnx alone** renders Piper VITS audio. Phonemes come from `piper-tts` (bundled espeak-ng data) or from Termux `espeak-ng -x -v fa` — both 100% local.
- Female Persian persona (`niloofar`) is a local pitch-shifted variant of `amir`, not a separate recorded female voice.
- Installed Shenava CTC models are Persian-only; auto FA/EN/mixed uses Whisper tiny.
- Whisper tiny is a compact model: exact proper-noun spelling can vary (e.g. "Bitcoin" sometimes "bit coin"); pronunciation lexicon improves TTS→ASR round-trips.
- Termux Python 3.14 + `sherpa-onnx` cp314 `android_24_arm64_v8a` wheels + `pkg install python-onnxruntime espeak-ng` are the intended on-phone stack; **not yet executed on a phone**, so device-side install/RAM/latency remain unverified.

## Install (once, on Termux)

```sh
cd ~/m-agent/magent-voice
bash install-termux.sh
```
Or manually:
```sh
pkg install python python-onnxruntime espeak-ng pulseaudio termux-api
pulseaudio --start --exit-idle-time=-1
pactl load-module module-sles-source
cd ~/m-agent/magent-voice
python -m venv --system-site-packages .venv
.venv/bin/pip install "sherpa-onnx>=2.0.0,<3"
.venv/bin/pip install --no-deps -e . pathvalidate
.venv/bin/magent-voice install
.venv/bin/magent-voice models
.venv/bin/magent-voice say "سلام، من ام‌جنت هستم" --orb
.venv/bin/magent-voice listen --orb
```

Grant Termux microphone permission (`termux-setup-storage` / Android permission prompt).
All downloaded weights live under `magent-voice/models/`; nothing outside this folder is modified.
Other Termux projects are untouched (isolated `.venv`, no global pip installs, no PATH changes).

## Features
1. Auto FA/EN/mixed detection (`text.detect_language` + Whisper tiny `language=""`).
2. Local STT (`asr`: `auto`, `lite`, `streaming`, `accurate`).
3. Natural local FA/EN TTS (`piper-tts` VITS, sentence-chunk streaming).
4. Personas (`amir`, `ganji`, `gyro`, `mana`, `niloofar`, `sara_en`, `alex_en`) with speed/pitch/tone variants.
5. Approximate tone detection + local response tone adjustment (`config/default.json:tts.tone_profiles`).
6. Streaming playback: first sentence plays while later sentences are still synthesized.
7. Instant barge-in: continuous VAD stops playback as soon as the user speaks.
8. Silero VAD end-of-speech detection.
9. FA/EN/technical pronunciation lexicon (`config/lexicon.json`).
10. `magent_voice.bridge.MagentBridge` connects to m-agent Conversation/Memory/orchestrator via direct import or loopback-only HTTP.
11. Orb sync: `VoiceEngine` emits `level` (0..1) events during speech and `listening` state during silence; feed `SignalOrb.level` in the front-end.

## Integration with m-agent front-end

`SignalOrb` (in `frontend/src/micro/SignalOrb.tsx`) accepts a `level` prop (0..1)
that overrides its internal rhythm — connect the engine's `level` events to it,
and `listening` events to its `state` prop for calm listening waves in silence.

## Verification status
Verified in the Linux x86_64 sandbox: model installation, VAD init, Whisper tiny
FA/EN transcription, NeMo CTC FA transcription, Piper FA/EN synthesis, lexicon,
tone/persona variants, sentence chunking, barge-in event emission, CLI.
**Not executed on a phone/Termux ARM64 device**: PulseAudio `module-sles-source`,
`parecord`, `paplay`, `termux-microphone-record`, and on-device RAM/latency.
