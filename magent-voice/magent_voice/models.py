"""Isolated model registry, downloader and integrity checks.

All models are free/open weights hosted on the official sherpa-onnx GitHub releases
(plus Mana-Persian-Piper on HuggingFace). Downloads happen once during install;
after that every inference is 100% offline.
"""
from __future__ import annotations
import hashlib, os, shutil, tarfile, tempfile, urllib.request
from dataclasses import dataclass
from pathlib import Path

RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
HF = "https://huggingface.co"

ROOT = Path(os.environ.get("MAGENT_VOICE_HOME") or Path(__file__).resolve().parents[1])
MODELS_DIR = ROOT / "models"
CONFIG_DIR = ROOT / "config"
CACHE_DIR = ROOT / ".cache"
LIB_DIR = ROOT / "lib"
# sherpa-onnx 2.0.4 Android wheel links against OrtGetApiBase@VERS_1.28.2.
# Termux's onnxruntime 1.32.0 exports VERS_1.32.0 -> bionic linker fails.
# Keep the matching 1.28.2 libonnxruntime.so inside magent-voice/lib/ (isolated).
ORT_URL = "https://github.com/csukuangfj/onnxruntime-libs/releases/download/v1.28.2/onnxruntime-android-1.28.2.zip"
ORT_SHA256 = "33847ad43bffe204699fd4a27f7f3603452a8cdaf2f9a44983a0bc31ffcf2da1"
ORT_SO = "jni/arm64-v8a/libonnxruntime.so"


@dataclass(frozen=True)
class ModelSpec:
    id: str
    tag: str                 # release tag
    archive: str             # .tar.bz2 or plain file
    required: tuple[str, ...]
    size_mb: float
    kind: str
    license: str
    url: str = ""
    optional: bool = False


def _gh(tag: str, archive: str) -> str:
    return f"{RELEASE}/{tag}/{archive}"


SPECS: dict[str, ModelSpec] = {
    # Multilingual Whisper tiny int8: 90+ languages incl. fa + en, auto language ID,
    # mixed Persian/English utterances. ~104 MB on disk (12 MB encoder + 86 MB decoder).
    "asr_multi": ModelSpec(
        "asr_multi", "asr-models", "sherpa-onnx-whisper-tiny.tar.bz2",
        ("tiny-encoder.int8.onnx", "tiny-decoder.int8.onnx", "tiny-tokens.txt"),
        99.0, "asr", "MIT",
        url=_gh("asr-models", "sherpa-onnx-whisper-tiny.tar.bz2")),
    # 6.9M NeMo FastConformer CTC: lightweight Persian ASR, 11.7 MB int8 (~14 MB on disk).
    "asr_fa_lite": ModelSpec(
        "asr_fa_lite", "asr-models",
        "sherpa-onnx-nemo-ctc-fa-shenava-rizeh-pizeh-v1.0-non-streaming-int8-2026-06-26.tar.bz2",
        ("model.int8.onnx", "tokens.txt"), 14.0, "asr", "CC-BY-NC-4.0",
        url=_gh("asr-models", "sherpa-onnx-nemo-ctc-fa-shenava-rizeh-pizeh-v1.0-non-streaming-int8-2026-06-26.tar.bz2")),
    # Streaming sibling for live partial captions (~11.7 MB int8).
    "asr_fa_stream": ModelSpec(
        "asr_fa_stream", "asr-models",
        "sherpa-onnx-nemo-ctc-fa-shenava-rizeh-pizeh-v1.0-streaming-int8-2026-06-26.tar.bz2",
        ("model.int8.onnx", "tokens.txt"), 14.0, "asr", "CC-BY-NC-4.0",
        url=_gh("asr-models", "sherpa-onnx-nemo-ctc-fa-shenava-rizeh-pizeh-v1.0-streaming-int8-2026-06-26.tar.bz2")),
    # Higher-accuracy Persian ASR (114M, int8 ~99 MB) — optional upgrade.
    "asr_fa_high": ModelSpec(
        "asr_fa_high", "asr-models",
        "sherpa-onnx-nemo-ctc-fa-shenava-koochik-v1.0-non-streaming-int8-2026-06-26.tar.bz2",
        ("model.int8.onnx", "tokens.txt"), 99.3, "asr", "CC-BY-NC-4.0", optional=True,
        url=_gh("asr-models", "sherpa-onnx-nemo-ctc-fa-shenava-koochik-v1.0-non-streaming-int8-2026-06-26.tar.bz2")),
    # Silero VAD int8 (~0.2 MB).
    "vad": ModelSpec(
        "vad", "asr-models", "silero_vad.int8.onnx",
        ("silero_vad.int8.onnx",), 0.2, "vad", "MIT",
        url=_gh("asr-models", "silero_vad.int8.onnx")),
    # Persian Piper VITS voices (int8 ~21 MB each).
    "tts_fa_amir": ModelSpec(
        "tts_fa_amir", "tts-models", "vits-piper-fa_IR-amir-medium-int8.tar.bz2",
        ("fa_IR-amir-medium.onnx", "tokens.txt", "espeak-ng-data"), 36.0, "tts", "CC0-1.0",
        url=_gh("tts-models", "vits-piper-fa_IR-amir-medium-int8.tar.bz2")),
    "tts_fa_ganji": ModelSpec(
        "tts_fa_ganji", "tts-models", "vits-piper-fa_IR-ganji-medium-int8.tar.bz2",
        ("fa_IR-ganji-medium.onnx", "tokens.txt", "espeak-ng-data"), 36.0, "tts", "CC0-1.0", optional=True,
        url=_gh("tts-models", "vits-piper-fa_IR-ganji-medium-int8.tar.bz2")),
    "tts_fa_gyro": ModelSpec(
        "tts_fa_gyro", "tts-models", "vits-piper-fa_IR-gyro-medium-int8.tar.bz2",
        ("fa_IR-gyro-medium.onnx", "tokens.txt", "espeak-ng-data"), 36.0, "tts", "CC0-1.0", optional=True,
        url=_gh("tts-models", "vits-piper-fa_IR-gyro-medium-int8.tar.bz2")),
    # Mana Persian Piper (HF, natural fa-IR voice).
    "tts_fa_mana": ModelSpec(
        "tts_fa_mana", "hf", "fa_IR-mana-medium.onnx",
        ("fa_IR-mana-medium.onnx", "tokens.txt", "espeak-ng-data"), 62.0, "tts", "Apache-2.0",
        optional=True, url=f"{HF}/MahtaFetrat/Mana-Persian-Piper/resolve/main/fa_IR-mana-medium.onnx"),
    # English Piper voices (int8 ~21 MB each).
    "tts_en_amy": ModelSpec(
        "tts_en_amy", "tts-models", "vits-piper-en_US-amy-medium-int8.tar.bz2",
        ("en_US-amy-medium.onnx", "tokens.txt", "espeak-ng-data"), 36.0, "tts", "CC0-1.0",
        url=_gh("tts-models", "vits-piper-en_US-amy-medium-int8.tar.bz2")),
    "tts_en_lessac": ModelSpec(
        "tts_en_lessac", "tts-models", "vits-piper-en_US-lessac-medium-int8.tar.bz2",
        ("en_US-lessac-medium.onnx", "tokens.txt", "espeak-ng-data"), 36.0, "tts", "CC0-1.0", optional=True,
        url=_gh("tts-models", "vits-piper-en_US-lessac-medium-int8.tar.bz2")),
}


def model_dir(model_id: str) -> Path:
    return MODELS_DIR / model_id


def is_installed(model_id: str) -> bool:
    spec = SPECS.get(model_id)
    if not spec:
        return False
    d = model_dir(model_id)
    if not d.is_dir():
        return False
    # ONNX name inside archive varies by voice; require tokens.txt + an .onnx + espeak for TTS.
    if spec.kind == "tts":
        return ((d / "tokens.txt").is_file() and any(d.glob("*.onnx"))
                and (d / "espeak-ng-data").is_dir())
    if spec.kind == "vad":
        return (d / "silero_vad.int8.onnx").is_file()
    if model_id == "asr_multi":
        return all((d / f).is_file() for f in spec.required)
    return (d / "tokens.txt").is_file() and any(d.glob("*.onnx"))


def model_paths(model_id: str) -> dict[str, Path]:
    """Return named file paths for a model independent of nested archive folders."""
    d = model_dir(model_id)
    spec = SPECS.get(model_id)
    if not spec:
        raise ValueError(f"Unknown model: {model_id}")
    out: dict[str, Path] = {}
    for rel in spec.required:
        p = d / rel
        if not p.is_file():
            matches = list(d.rglob(rel))
            if matches:
                p = matches[0]
        out[rel] = p
    return out


def onnx_path(model_id: str) -> Path:
    d = model_dir(model_id)
    spec = SPECS.get(model_id)
    if spec and spec.kind == "vad":
        return d / "silero_vad.int8.onnx"
    if model_id == "tts_fa_mana":
        return d / "fa_IR-mana-medium.onnx"
    onnx = sorted(d.glob("*.onnx"))
    if not onnx:
        raise FileNotFoundError(f"Model '{model_id}' not installed; run magent-voice install")
    return onnx[0]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "magent-voice/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r, dest.open("wb") as out:
        shutil.copyfileobj(r, out, 1 << 20)


def install_model(model_id: str, *, force: bool = False) -> dict:
    spec = SPECS.get(model_id)
    if not spec:
        raise ValueError(f"Unknown model: {model_id}")
    if is_installed(model_id) and not force:
        return {"id": model_id, "status": "already-installed", "dir": str(model_dir(model_id))}
    dest = model_dir(model_id)
    dest.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    url = spec.url or _gh(spec.tag, spec.archive)
    tmp = CACHE_DIR / (spec.archive + ".part")
    _download(url, tmp)
    if spec.archive.endswith(".tar.bz2"):
        # Extract only required files (+ espeak-ng-data for TTS). Sherpa-onnx
        # archives also bundle fp32 weights, testdata and duplicate folders;
        # skipping them saves ~150 MB of phone storage.
        wanted = {Path(r).name for r in spec.required}
        with tarfile.open(tmp, "r:bz2") as tf:
            for m in tf.getmembers():
                if m.issym() or m.islnk():
                    continue
                rel = Path(m.name)
                parts = rel.parts
                # Strip a single leading archive folder if present.
                if len(parts) > 1 and parts[0] not in wanted and parts[0] != "espeak-ng-data":
                    rel = Path(*parts[1:])
                if ".." in rel.parts or not rel.parts:
                    continue
                is_data = spec.kind == "tts" and (rel.parts[0] == "espeak-ng-data")
                if rel.name not in wanted and not is_data:
                    continue
                m.name = str(rel)
                tf.extract(m, dest, filter="data")
    else:
        shutil.copy2(tmp, dest / (spec.required[0] if spec.kind == "vad" or model_id == "tts_fa_mana" else spec.archive))
    tmp.unlink(missing_ok=True)

    # Mana on HF ships only the ONNX + JSON; link espeak-ng-data & tokens from amir.
    if model_id == "tts_fa_mana":
        base = model_dir("tts_fa_amir")
        if (base / "espeak-ng-data").is_dir() and not (dest / "espeak-ng-data").exists():
            shutil.copytree(base / "espeak-ng-data", dest / "espeak-ng-data")
        if (base / "tokens.txt").is_file() and not (dest / "tokens.txt").exists():
            shutil.copy2(base / "tokens.txt", dest / "tokens.txt")

    ok = is_installed(model_id)
    return {"id": model_id, "status": "installed" if ok else "incomplete",
            "dir": str(dest), "sha256_archive": sha256(dest / spec.archive) if (dest / spec.archive).is_file() else ""}


def is_android_arm64() -> bool:
    import platform, sys
    return (bool(os.environ.get("TERMUX_VERSION")) or Path("/system/build.prop").is_file()
            or (sys.platform.startswith("linux") and platform.machine() in ("aarch64", "arm64")))


def ort_lib_path() -> Path:
    return LIB_DIR / "libonnxruntime.so"


def install_ort(*, force: bool = False) -> dict:
    """Install matching ONNX Runtime 1.28.2 arm64 lib inside magent-voice/lib/.

    Only needed on Android/Termux: sherpa-onnx's Android wheel requires
    OrtGetApiBase@VERS_1.28.2, while system onnxruntime exports a different version.
    Does not modify Termux's system libraries or other projects.
    """
    target = ort_lib_path()
    if target.is_file() and sha256(target) == ORT_SHA256 and not force:
        return {"status": "already-installed", "path": str(target), "sha256": ORT_SHA256}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = CACHE_DIR / "onnxruntime-android-1.28.2.zip"
    if force or not zip_path.is_file():
        _download(ORT_URL, zip_path)
    import zipfile
    with zipfile.ZipFile(zip_path) as zf:
        data = zf.read(ORT_SO)
    h = hashlib.sha256(data).hexdigest()
    if h != ORT_SHA256:
        raise RuntimeError(f"ONNX Runtime checksum mismatch: {h} != {ORT_SHA256}")
    target.write_bytes(data)
    target.chmod(0o644)
    return {"status": "installed", "path": str(target), "sha256": h}


def install_defaults(*, include_streaming: bool = True, include_mana: bool = False) -> list[dict]:
    if is_android_arm64():
        install_ort()
    ids = ["vad", "asr_multi", "asr_fa_lite", "tts_fa_amir", "tts_en_amy"]
    if include_streaming:
        ids.append("asr_fa_stream")
    if include_mana:
        ids.append("tts_fa_mana")
    return [install_model(i) for i in ids]


def installed_report() -> dict:
    return {i: {"installed": is_installed(i), "size_mb": s.size_mb, "license": s.license,
                "kind": s.kind, "optional": s.optional} for i, s in SPECS.items()}
