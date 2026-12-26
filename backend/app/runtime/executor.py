"""Universal Execution Runtime facade — integrates all existing engines into one path.

Every agent and every model (native tool calling or text-JSON fallback) reaches the
same ToolRegistry.execute() dispatch. This facade adds:
  - capability discovery and honest reporting
  - automatic installation of missing CLI tools (with permission checks)
  - uploaded-file visibility for the shell/filesystem
  - progressive streaming and resource/isolation telemetry
"""
from __future__ import annotations
from typing import Any
from app.core import config
from app.core.events import events
from app.core.security import check_permission
from app.files.manager import files
from app.runtime.manifest import (
    RUNTIME_DOMAINS, UNIVERSAL_CORE_TOOLS, access_tools, runtime_manifest,
)
from app.terminal.executor import terminal


class UniversalRuntime:
    def __init__(self) -> None:
        self.terminal = terminal

    @staticmethod
    def access_tools(agent_id: str | None, *, available: set[str] | None = None) -> list[str]:
        return access_tools(agent_id, available=available)

    @staticmethod
    def capabilities(*, available_tools: set[str] | None = None) -> dict[str, Any]:
        return runtime_manifest(available_tools=available_tools)

    @staticmethod
    def isolation() -> dict[str, Any]:
        return terminal.isolation_report()

    @staticmethod
    def uploaded_files() -> list[dict[str, Any]]:
        """Uploads live directly under workspace/uploads — visible to shell and tools."""
        try:
            return files.list_dir("uploads")
        except Exception:
            return []

    @staticmethod
    def ensure_upload_visible(path: str) -> str:
        """Verify an uploaded path is inside the workspace and return its shell-safe relative path."""
        p = files.resolve(path, must_exist=True)
        return files.rel(p)

    async def install(self, tool: str, *, run_id: str | None = None,
                      agent_id: str | None = None) -> dict[str, Any]:
        """Explicit or automatic install of a missing CLI/tool, honoring permissions."""
        if tool not in self.terminal.INSTALLABLE:
            return {"installed": False, "tool": tool,
                    "message": f"No automatic installer registered for '{tool}'"}
        return await self.terminal.ensure_command(tool, task_id=run_id, agent_id=agent_id)

    async def run(self, command: str, *, cwd: str = "", timeout: int | None = None,
                  run_id: str | None = None, agent_id: str | None = None,
                  authorized_destructive: bool = False,
                  on_output: Any = None) -> dict[str, Any]:
        """Execute a real shell command through the single terminal engine."""
        return await self.terminal.execute(
            command, cwd=cwd, timeout=timeout, task_id=run_id, agent_id=agent_id,
            authorized_destructive=authorized_destructive, on_output=on_output,
        )

    async def preflight(self, tool_id: str, arguments: dict, ctx: dict) -> dict[str, Any] | None:
        """Runtime guard invoked by ToolRegistry before any handler runs.

        Returns a blocking result dict only when the operation is denied; None to proceed.
        Never fakes success or bypasses permissions.
        """
        ok, reason = check_permission("execute",
                                      authorized_destructive=bool(ctx.get("authorized_destructive")))
        if not ok and tool_id in {"terminal_execute", "python_execute", "node_execute", "run_script"}:
            return {"status": "denied", "error": reason}
        # Make uploaded files immediately addressable by relative path from workspace root.
        if ctx.get("attachments") and tool_id.startswith(("terminal_", "python_", "node_", "file_", "document_", "vision_")):
            for p in ctx["attachments"][:8]:
                try:
                    self.ensure_upload_visible(p)
                except Exception:
                    pass
        return None


runtime = UniversalRuntime()
