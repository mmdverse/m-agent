"""Universal Execution Runtime (UER) — model-independent, provider-independent tool execution."""
from app.runtime.executor import runtime, UniversalRuntime
from app.runtime.manifest import (
    RUNTIME_DOMAINS, UNIVERSAL_CORE_TOOLS, access_tools, cli_capabilities, runtime_manifest,
)

__all__ = [
    "runtime", "UniversalRuntime", "RUNTIME_DOMAINS", "UNIVERSAL_CORE_TOOLS",
    "access_tools", "cli_capabilities", "runtime_manifest",
]
