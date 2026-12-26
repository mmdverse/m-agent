"""magent-voice: fully local Persian + English voice engine for m-agent on Termux/ARM64.

Lazy exports so `from magent_voice.models import install_ort` works *before* the
matching ONNX Runtime library is downloaded (otherwise importing sherpa_onnx
during bootstrap fails on Android with `cannot locate symbol OrtGetApiBase`).
"""
__version__ = "0.1.0"
__all__ = ["VoiceEngine", "VoiceEvent", "MagentBridge", "build_bridge", "__version__"]


def __getattr__(name):
    if name in ("VoiceEngine", "VoiceEvent"):
        from . import engine
        return getattr(engine, name)
    if name in ("MagentBridge", "build_bridge"):
        from . import bridge
        return getattr(bridge, name)
    raise AttributeError(name)
