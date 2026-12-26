"""Loopback-only WebSocket bridge for SignalOrb + chat-box mic button.

Zero extra dependencies (stdlib socket + RFC6455 handshake/frame encoding).
Listens only on 127.0.0.1 so no audio or events ever leave the device.

Outbound events consumed by `frontend/src/micro/useVoiceOrb.ts`:
  {"kind": "level", "level": 0..1}           -> SignalOrb.level (word-synced ripples)
  {"kind": "listening", "text": "listening"} -> SignalOrb.state='listening' (calm waves)
  {"kind": "speaking", ...}                  -> SignalOrb.state='speaking'
  {"kind": "dictation_done", "text": ...}    -> chat-box mic transcript

Inbound commands from the chat box:
  {"cmd": "dictate"}            -> local VAD + STT, returns dictation_done
  {"cmd": "speak", "text": ...} -> local TTS + Orb level stream
  {"cmd": "stop"}               -> instant barge-in / stop playback
"""
from __future__ import annotations
import base64, hashlib, json, socket, struct, threading
from typing import Callable

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _recv_exact(conn: socket.socket, pending: bytearray, n: int) -> bytes:
    while len(pending) < n:
        chunk = conn.recv(max(4096, n - len(pending)))
        if not chunk:
            raise ConnectionError("closed")
        pending.extend(chunk)
    out = bytes(pending[:n])
    del pending[:n]
    return out


def _read_client_frame(conn: socket.socket, pending: bytearray) -> tuple[int, str]:
    """Read one masked RFC6455 client text frame; return (opcode, text)."""
    hdr = _recv_exact(conn, pending, 2)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", _recv_exact(conn, pending, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _recv_exact(conn, pending, 8))[0]
    mask = _recv_exact(conn, pending, 4) if masked else b""
    data = _recv_exact(conn, pending, length)
    if masked:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return opcode, data.decode("utf8", "replace")


class OrbEventServer:
    def __init__(self, port: int = 8766, host: str = "127.0.0.1",
                 on_command: Callable[[dict], None] | None = None):
        self.host, self.port = host, port
        self.on_command = on_command
        self._clients: set[socket.socket] = set()
        self._lock = threading.RLock()
        self._srv: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._srv:
            return
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((self.host, self.port))
        self._srv.listen(8)
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        assert self._srv
        while True:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            pending = bytearray(conn.recv(4096))
            sep = pending.find(b"\r\n\r\n")
            if sep < 0:
                conn.close()
                return
            req = bytes(pending[:sep + 4]).decode("latin1", "replace")
            del pending[:sep + 4]
            if "upgrade: websocket" not in req.lower():
                conn.close()
                return
            key = ""
            for line in req.splitlines():
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            with self._lock:
                self._clients.add(conn)
            conn.sendall((f"HTTP/1.1 101 Switching Protocols\r\n"
                          f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
            while True:
                opcode, text = _read_client_frame(conn, pending)
                if opcode == 8:  # close
                    break
                if opcode == 9:  # ping -> pong
                    conn.sendall(bytes([0x8A, 0x80]) + b"\x00\x00\x00\x00")
                    continue
                if opcode == 1 and self.on_command:
                    try:
                        self.on_command(json.loads(text))
                    except (ValueError, TypeError):
                        pass
        except (OSError, ConnectionError):
            pass
        finally:
            with self._lock:
                self._clients.discard(conn)
            try:
                conn.close()
            except OSError:
                pass

    def emit(self, event) -> dict:
        """Broadcast a VoiceEvent (or dict) as one unmasked WebSocket text frame."""
        payload = event if isinstance(event, dict) else {
            "kind": event.kind, "text": event.text,
            "level": round(float(event.level), 3), "data": event.data}
        raw = json.dumps(payload, ensure_ascii=False).encode("utf8")
        frame = bytearray([0x81])
        n = len(raw)
        if n < 126:
            frame.append(0x80 | n)
        elif n < 65536:
            frame.append(0x80 | 126)
            frame.extend(struct.pack("!H", n))
        else:
            frame.append(0x80 | 127)
            frame.extend(struct.pack("!Q", n))
        frame.extend(raw)
        with self._lock:
            dead = []
            for c in list(self._clients):
                try:
                    c.sendall(frame)
                except OSError:
                    dead.append(c)
            for c in dead:
                self._clients.discard(c)
        return payload

    def stop(self) -> None:
        with self._lock:
            for c in list(self._clients):
                try:
                    c.close()
                except OSError:
                    pass
            self._clients.clear()
        if self._srv:
            self._srv.close()
            self._srv = None
