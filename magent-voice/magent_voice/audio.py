"""Local audio I/O: 16 kHz mono PCM16 capture/playback on Termux and generic Linux.

Termux: PulseAudio provides live 16 kHz mono frames (`parecord --raw`) for
streaming VAD + barge-in. `termux-microphone-record` is a file-based fallback.
Nothing here uses a network service or desktop-only PortAudio assumption.
"""
from __future__ import annotations
import os, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

SAMPLE_RATE = 16000


def is_termux() -> bool:
    return bool(os.environ.get("TERMUX_VERSION") or "/data/data/com.termux" in sys.prefix)


class Microphone:
    """Push 16 kHz mono int16 PCM frames into `on_chunk` until stopped."""

    def __init__(self, on_chunk, sample_rate: int = SAMPLE_RATE, backend: str = "auto",
                 pulse_source: str = "module-sles-source"):
        self.on_chunk = on_chunk
        self.sample_rate = sample_rate
        self.backend = backend
        self.pulse_source = pulse_source
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self.error: str | None = None

    def _choose_backend(self) -> str:
        if self.backend != "auto":
            return self.backend
        if shutil.which("parecord"):
            return "pulse"
        if shutil.which("termux-microphone-record"):
            return "termux-api"
        if shutil.which("arecord"):
            return "alsa"
        return "none"

    def start(self) -> None:
        backend = self._choose_backend()
        if backend == "none":
            self.error = ("No local microphone backend found. On Termux run: "
                          "pkg install pulseaudio termux-api; pulseaudio --start --exit-idle-time=-1")
            return
        if backend == "pulse":
            self._start_pulse()
        elif backend == "termux-api":
            self._start_termux_api()
        elif backend == "alsa":
            self._start_alsa()

    def _pump_pipe(self, stream, chunk_bytes: int = 1024) -> None:
        try:
            while not self._stop.is_set():
                data = stream.read(chunk_bytes)
                if not data:
                    break
                self.on_chunk(data)
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
        finally:
            self._stop.set()

    def _start_pulse(self) -> None:
        # Ensure a low-latency Android capture module is loaded (Termux only).
        if is_termux():
            subprocess.run(["pactl", "load-module", self.pulse_source],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        cmd = ["parecord", "--raw", "--format=s16le", "--rate", str(self.sample_rate),
               "--channels=1", "--latency-msec=20"]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert self._proc.stdout
        self._thread = threading.Thread(target=self._pump_pipe, args=(self._proc.stdout,), daemon=True)
        self._thread.start()

    def _start_alsa(self) -> None:
        cmd = ["arecord", "-f", "S16_LE", "-r", str(self.sample_rate), "-c", "1", "-t", "raw"]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert self._proc.stdout
        self._thread = threading.Thread(target=self._pump_pipe, args=(self._proc.stdout,), daemon=True)
        self._thread.start()

    def _start_termux_api(self) -> None:
        """File-based fallback: records to a WAV, then streams PCM after finish."""
        path = Path(tempfile.mktemp(suffix=".wav", prefix="magent_voice_"))
        cmd = ["termux-microphone-record", "-f", str(path), "-l", "12", "-r", str(self.sample_rate), "-e", "wav"]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        def feed():
            try:
                self._proc.wait()
                if path.is_file():
                    self.on_chunk(path.read_bytes())
            except Exception as exc:  # noqa: BLE001
                self.error = str(exc)
            finally:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

        self._thread = threading.Thread(target=feed, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            if self.backend == "termux-api" or (self.backend == "auto" and not shutil.which("parecord")):
                subprocess.run(["termux-microphone-record", "-q"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        if self._thread:
            self._thread.join(timeout=2)


class Speaker:
    """Play 16 kHz mono PCM16 with immediate stop for barge-in."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, backend: str = "auto"):
        self.sample_rate = sample_rate
        self.backend = backend
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def _choose_backend(self) -> str:
        if self.backend != "auto":
            return self.backend
        for tool in ("paplay", "aplay", "termux-tts-speak"):
            if shutil.which(tool):
                return tool
        return "none"

    def play(self, pcm: bytes | memoryview, sample_rate: int | None = None,
             on_level=None, level_interval_ms: int = 45) -> bool:
        """Blocking playback; returns False if interrupted via stop()."""
        sr = sample_rate or self.sample_rate
        self._stop.clear()
        backend = self._choose_backend()
        if backend == "none":
            return False
        raw = bytes(pcm)
        cmd = ([backend, "--raw", "--format=s16le", "--rate", str(sr), "--channels=1"]
               if backend == "paplay" else
               ["aplay", "-f", "S16_LE", "-r", str(sr), "-c", "1", "-t", "raw"])
        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)

        def level_loop():
            step = max(1, int(sr * level_interval_ms / 1000)) * 2
            pos = 0
            import array
            while not self._stop.is_set() and pos < len(raw):
                seg = raw[pos:pos + step]
                pos += step
                if on_level and len(seg) >= 2:
                    a = array.array("h")
                    a.frombytes(seg[:len(seg) - len(seg) % 2])
                    peak = max((abs(x) for x in a), default=0) / 32768.0
                    on_level(min(1.0, peak * 1.6))
                self._stop.wait(level_interval_ms / 1000.0)

        if on_level:
            self._thread = threading.Thread(target=level_loop, daemon=True)
            self._thread.start()
        try:
            assert self._proc.stdin
            # Write in small slices so stop() interrupts promptly.
            step = 4096
            for i in range(0, len(raw), step):
                if self._stop.is_set():
                    break
                self._proc.stdin.write(raw[i:i + step])
                self._proc.stdin.flush()
            self._proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        self._proc.wait(timeout=3)
        if self._thread:
            self._thread.join(timeout=1)
        return not self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._proc.kill()
