"""magent-voice: fully local Persian + English voice engine for m-agent on Termux/ARM64."""
from .engine import VoiceEngine, VoiceEvent
from .bridge import MagentBridge, build_bridge

__version__ = "0.1.0"
__all__ = ["VoiceEngine", "VoiceEvent", "MagentBridge", "build_bridge", "__version__"]
