"""Command line for magent-voice (fully local)."""
from __future__ import annotations
import argparse, json, sys, time
from .config import load_config, load_lexicon, save_config, save_lexicon
from .engine import VoiceEngine
from .models import SPECS, install_defaults, install_model, installed_report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="magent-voice", description="Local FA/EN voice engine for m-agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("install", help="Download local models (once; offline afterwards)")
    p_install = sub.add_parser("install-model", help="Download one optional model")
    p_install.add_argument("model", choices=sorted(SPECS))
    sub.add_parser("models", help="List model installation status")
    sub.add_parser("config", help="Print active config")
    p_say = sub.add_parser("say", help="Synthesize and play local speech")
    p_say.add_argument("text", nargs="+")
    p_say.add_argument("--persona", default=None)
    p_say.add_argument("--tone", default=None)
    p_say.add_argument("--level", action="store_true", help="Emit orb level events")
    p_say.add_argument("--orb", action="store_true", help="Broadcast events on loopback WS for SignalOrb")
    p_asr = sub.add_parser("asr", help="Transcribe a local 16 kHz mono PCM16/WAV file")
    p_asr.add_argument("file")
    p_asr.add_argument("--profile", default=None)
    p_listen = sub.add_parser("listen", help="Live local VAD + STT + m-agent reply")
    p_listen.add_argument("--persona", default=None)
    p_listen.add_argument("--seconds", type=float, default=15.0)
    p_listen.add_argument("--orb", action="store_true", help="Broadcast events on loopback WS for SignalOrb")
    p_lex = sub.add_parser("lexicon", help="Print pronunciation lexicon")
    p_serve = sub.add_parser("serve", help="Run local voice service for the chat-box mic button + Orb")
    p_serve.add_argument("--auto-listen", action="store_true",
                         help="Keep VAD listening continuously for hands-free barge-in")

    args = ap.parse_args(argv)
    if args.cmd == "install":
        print(json.dumps(install_defaults(), ensure_ascii=False, indent=2))
    elif args.cmd == "install-model":
        print(json.dumps(install_model(args.model), ensure_ascii=False, indent=2))
    elif args.cmd == "models":
        print(json.dumps(installed_report(), ensure_ascii=False, indent=2))
    elif args.cmd == "config":
        print(json.dumps(load_config(), ensure_ascii=False, indent=2))
    elif args.cmd == "lexicon":
        print(json.dumps(load_lexicon(), ensure_ascii=False, indent=2))
    elif args.cmd == "say":
        engine = VoiceEngine(orb=args.orb, on_event=lambda e: print(f"[{e.kind}] {e.text} {e.level:.2f}"
                                                      if e.kind == "level" else f"[{e.kind}] {e.text}",
                                                      flush=True) if args.level or e.kind != "level" else None)
        ok = engine.speak(" ".join(args.text), persona=args.persona, tone=args.tone)
        return 0 if ok else 1
    elif args.cmd == "asr":
        from pathlib import Path
        data = Path(args.file).read_bytes()
        # Skip WAV header if present.
        if data[:4] == b"RIFF" and b"data" in data[:128]:
            data = data[data.find(b"data", 12) + 8:]
        engine = VoiceEngine()
        print(engine.transcribe_pcm(data, profile=args.profile))
    elif args.cmd == "serve":
        engine = VoiceEngine(orb=True)
        print("magent-voice local service on ws://127.0.0.1:"
              f"{engine.cfg['bridge'].get('ws_port', 8766)}/voice-events", flush=True)
        if args.auto_listen:
            engine.start_listening()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            engine.stop_listening()
    elif args.cmd == "listen":
        engine = VoiceEngine(orb=args.orb, on_event=lambda e: print(f"[{e.kind}] {e.text}", flush=True))
        engine.start_listening()
        text = engine.wait_for_utterance(timeout=args.seconds)
        if not text:
            print("[final] (no speech detected)")
            return 0
        engine.turn(text, persona=args.persona)
        engine.stop_listening()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
