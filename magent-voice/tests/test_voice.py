"""Local (sandbox) unit & smoke tests for magent-voice."""
import json
import numpy as np
import pytest
import sherpa_onnx as sonnx

from magent_voice.config import load_config, load_lexicon
from magent_voice.engine import VoiceEngine, VoiceEvent
from magent_voice.models import SPECS, installed_report, is_installed, model_paths
from magent_voice.text import apply_lexicon, detect_language, detect_tone, normalize_for_tts, split_sentences


def test_language_detection():
    assert detect_language("سلام دنیا") == "fa"
    assert detect_language("Check the Bitcoin price") == "en"
    assert detect_language("قیمت Bitcoin را چک کن") == "mixed"
    assert detect_language("termux", "fa") == "en"


def test_tone_detection():
    assert detect_tone("چرا این کار خراب شد؟") == "frustrated" or detect_tone("چرا این کار خراب شد؟") == "curious"
    assert detect_tone("ممنون، عالی بود") == "positive"
    assert detect_tone("چطور می‌توانم سرور را دیپلوی کنم؟") == "curious"
    assert detect_tone("امروز Conversely") == "neutral"


def test_lexicon_and_normalization():
    lex = load_lexicon()
    assert "SSH" in lex["fa"] and "SSH" in lex["en"]
    assert "ام جنت" in apply_lexicon("m-agent را باز کن", lex)
    assert "em agent" in apply_lexicon("open m-agent", lex, "en")
    assert "\u200c" not in normalize_for_tts("ام\u200cجنت", lex)
    assert split_sentences("سلام. چطور هستی؟ خوبم، ممنون.") == ["سلام.", "چطور هستی؟", "خوبم،", "ممنون."]


def test_models_installed():
    rep = installed_report()
    for mid in ("vad", "asr_multi", "asr_fa_lite", "asr_fa_stream", "tts_fa_amir", "tts_en_amy"):
        assert rep[mid], f"{mid} not installed"
        assert SPECS[mid].license in ("MIT", "CC-BY-NC-4.0", "Apache-2.0", "CC0-1.0")
    assert model_paths("asr_multi")["tiny-encoder.int8.onnx"].is_file()


def test_vad_loads():
    e = VoiceEngine()
    assert isinstance(e.vad(), sonnx.VoiceActivityDetector)


def test_whisper_auto_lang_and_asr():
    e = VoiceEngine()
    assert e.detect_asr_language() == "multilingual-auto"
    pcm, sr = e.synthesize("Hello, check the Bitcoin price please.", persona="sara_en")
    assert len(pcm) > 1000 and sr == 22050
    # Resample to 16 kHz mono for ASR
    a = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    b = np.interp(np.arange(int(len(a) * 16000 / sr)), np.arange(len(a)), a)
    wav16 = (np.clip(b, -1, 1) * 32767).astype("<i2").tobytes()
    txt = e.transcribe_pcm(wav16, profile="auto")
    assert "price" in txt.lower() and "bit" in txt.lower()


def test_nemo_fa_asr():
    e = VoiceEngine()
    pcm, sr = e.synthesize("سلام من ام جنت هستم")
    a = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    b = np.interp(np.arange(int(len(a) * 16000 / sr)), np.arange(len(a)), a)
    wav16 = (np.clip(b, -1, 1) * 32767).astype("<i2").tobytes()
    txt = e.transcribe_pcm(wav16, profile="lite")
    assert len(txt) >= 3


def test_persian_and_english_tts_personas_and_tone():
    e = VoiceEngine()
    fa, sr = e.synthesize("سلام، من ام‌جنت هستم", persona="amir", tone="warm")
    assert len(fa) > 10000 and sr == 22050
    female, _ = e.synthesize("سلام، من ام‌جنت هستم", persona="niloofar", tone="curious")
    assert len(female) > 10000
    en, _ = e.synthesize("Hello from m-agent", persona="sara_en")
    assert len(en) > 5000
    p_a = e._tone_params("amir", "neutral")
    p_b = e._tone_params("amir", "frustrated")
    assert p_a["speed"] != p_b["speed"] and p_a["length_scale"] != p_b["length_scale"]


def test_streaming_events_and_barge_in():
    events = []
    e = VoiceEngine(on_event=events.append)
    # No audio backend on this sandbox: playback reports False, but events still exercise streaming.
    ok = e.speak("سلام. چطور می‌توانم کمک کنم؟")
    assert isinstance(ok, bool)
    kinds = [x.kind for x in events]
    assert "speaking" in kinds and "interrupted" in kinds
    assert all(isinstance(x, VoiceEvent) for x in events)


def test_bridge_loopback_guard():
    from magent_voice.bridge import _check_local
    with pytest.raises(ValueError):
        _check_local("https://example.com")


def test_streaming_generator_starts_early():
    """A reply iterator emits speaking/synthesis before the full text is supplied."""
    events = []
    e = VoiceEngine(on_event=events.append)
    def gen():
        yield "سلام."
        yield "这是一个不应卡住直通流的测试."  # ignored whitespace/punctuation handling
        yield "چطور می‌توانم کمک کنم؟"
    e.speak_stream(gen(), persona="amir")
    assert any(x.kind == "speaking" for x in events)


def test_bridge_conversation_and_local_guard():
    from magent_voice.bridge import MagentBridge, _check_local
    with pytest.raises(ValueError):
        _check_local("https://api.example.com")
    b = MagentBridge(backend_url="http://127.0.0.1:18999", timeout=1.0)
    assert b.conversation_id is None
    assert b("سلام") is None  # no local backend running -> graceful fallback


def test_bridge_conversation_continuity_via_loopback():
    from magent_voice.bridge import MagentBridge
    """Verify bridge sends conversation_id and reads assistant Message locally."""
    import http.server, threading
    calls = []
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def _send(self, obj):
            body = json.dumps(obj).encode("utf8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            d = json.loads(self.rfile.read(n))
            calls.append(("POST", d))
            self._send({"run_id": "run-x", "conversation_id": d.get("conversation_id") or "conv-42",
                        "status": "queued"})
        def do_GET(self):
            calls.append(("GET", self.path))
            self._send({"id": "conv-42", "messages": [
                {"role": "user", "content": "سلام"},
                {"role": "assistant", "content": "سلام، من ام‌جنت هستم"}]})
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        b = MagentBridge(backend_url=f"http://127.0.0.1:{srv.server_port}", timeout=2.0)
        assert b("سلام") == "سلام، من ام‌جنت هستم"
        assert b.conversation_id == "conv-42"
        assert b("قیمت بیت کوین؟") == "سلام، من ام‌جنت هستم"
        assert calls[2][1]["conversation_id"] == "conv-42"
    finally:
        srv.shutdown()


def test_orb_event_server_loopback():
    """Verify loopback WebSocket sends level + listening events to SignalOrb hook."""
    import base64, os, socket
    from magent_voice.orb import OrbEventServer
    from magent_voice.engine import VoiceEvent
    srv = OrbEventServer(port=18777)
    srv.start()
    try:
        c = socket.create_connection(("127.0.0.1", 18777), timeout=2)
        key = base64.b64encode(os.urandom(16)).decode()
        c.sendall((f"GET /voice-events HTTP/1.1\r\nHost: 127.0.0.1:18777\r\n"
                   f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        handshake = c.recv(1024)
        assert b"101 Switching Protocols" in handshake
        srv.emit(VoiceEvent("level", level=0.73))
        frame = c.recv(1024)
        assert frame[0] == 0x81
        assert b'"kind": "level"' in frame and b'0.73' in frame
        c.close()
    finally:
        srv.stop()


def test_orb_ws_chatbox_mic_commands():
    """Chat-box mic button commands over loopback WS drive dictate + speak events."""
    import base64, os, socket, struct
    from magent_voice.engine import VoiceEngine
    from magent_voice.orb import OrbEventServer

    e = VoiceEngine(orb=False)
    e.start_listening = lambda: e.emit("listening", text="listening")
    e.stop_listening = lambda: None
    e.wait_for_utterance = lambda timeout=15.0: "قیمت بیت کوین را چک کن"
    srv = OrbEventServer(port=18778, on_command=e._on_orb_command)
    e.orb_server = srv
    srv.start()
    try:
        c = socket.create_connection(("127.0.0.1", 18778), timeout=3)
        key = base64.b64encode(os.urandom(16)).decode()
        c.sendall((f"GET /voice-events HTTP/1.1\r\nHost: 127.0.0.1:18778\r\n"
                   f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        assert b"101 Switching Protocols" in c.recv(1024)
        for cmd in ({"cmd": "dictate"}, {"cmd": "speak", "text": "سلام"}):
            raw = json.dumps(cmd, ensure_ascii=False).encode()
            mask = os.urandom(4)
            masked = bytes(b ^ mask[i % 4] for i, b in enumerate(raw))
            c.sendall(bytes([0x81, 0x80 | len(raw)]) + mask + masked)
        got = b""
        for _ in range(8):
            c.settimeout(2)
            try:
                got += c.recv(4096)
            except socket.timeout:
                break
            if b"dictation_done" in got and b"speaking" in got:
                break
        assert b"dictation_done" in got and "قیمت بیت کوین".encode() in got
        assert b"speaking" in got
        # RFC 6455: server-to-client frames MUST NOT be masked (Chromium rejects masked frames).
        assert (got[0] == 0x81 or got[0] == 0x89) and (got[1] & 0x80) == 0
        c.close()
    finally:
        srv.stop()


def test_android_ort_isolation_config():
    """Android arm64 wheel needs VERS_1.28.2; isolated lib + wrapper prevent system conflicts."""
    from pathlib import Path
    from magent_voice.models import ORT_SHA256, ORT_SO, ORT_URL, ort_lib_path
    assert "1.28.2" in ORT_URL and ORT_SO.endswith("arm64-v8a/libonnxruntime.so")
    assert len(ORT_SHA256) == 64
    assert ort_lib_path().name == "libonnxruntime.so"
    root = Path(__file__).resolve().parents[1]
    assert "LD_LIBRARY_PATH" in (root / "magent-voice.sh").read_text()
    assert "LD_LIBRARY_PATH" in (root / "start-voice.sh").read_text()


def test_browser_pcm_dictation_commands():
    """Browser mic PCM is recognized locally (Silero/Whisper on device), no Web Speech API."""
    import base64, os, socket
    from magent_voice.engine import VoiceEngine
    from magent_voice.orb import OrbEventServer

    e = VoiceEngine()
    e.transcribe_pcm = lambda pcm, profile=None: "سلام دنیا" if len(pcm) > 1000 else ""
    srv = OrbEventServer(port=18779, on_command=e._on_orb_command)
    e.orb_server = srv
    srv.start()
    try:
        c = socket.create_connection(("127.0.0.1", 18779), timeout=3)
        key = base64.b64encode(os.urandom(16)).decode()
        c.sendall((f"GET /voice-events HTTP/1.1\r\nHost: 127.0.0.1:18779\r\n"
                   f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        assert b"101 Switching Protocols" in c.recv(1024)

        def send(obj):
            import struct
            raw = json.dumps(obj).encode()
            mask = os.urandom(4)
            hdr = bytearray([0x81])
            if len(raw) < 126:
                hdr.append(0x80 | len(raw))
            elif len(raw) < 65536:
                hdr.append(0x80 | 126)
                hdr.extend(struct.pack("!H", len(raw)))
            else:
                hdr.append(0x80 | 127)
                hdr.extend(struct.pack("!Q", len(raw)))
            c.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(raw)))

        send({"cmd": "dictate_start"})
        send({"cmd": "pcm", "data": base64.b64encode(b"\x01\x00" * 800).decode()})
        send({"cmd": "dictate_end"})
        got = b""
        for _ in range(6):
            c.settimeout(1.5)
            try:
                got += c.recv(4096)
            except socket.timeout:
                break
            if b"dictation_done" in got:
                break
        assert b'"listening"' in got and b"dictation_done" in got
        assert "سلام دنیا".encode() in got
        assert b'"source": "browser"' in got
        c.close()
    finally:
        srv.stop()
