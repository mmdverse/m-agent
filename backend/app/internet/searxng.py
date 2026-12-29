"""Manage a genuine local SearXNG metasearch instance (no Docker/nginx required)."""
from __future__ import annotations

import asyncio
import os, secrets, subprocess, time
from pathlib import Path
from typing import Any
import httpx

from app.core import config
from app.core.config import redact_secrets


class SearXNGManager:
    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self.last_error = ""
        self.pid_file = config.DATA_DIR / "searxng.pid"

    @property
    def url(self) -> str:
        return config.SEARXNG_URL.rstrip("/")

    @property
    def is_local(self) -> bool:
        return not os.getenv("M_AGENT_SEARXNG_URL", "").strip()

    def _running_pid(self) -> int | None:
        if self._proc and self._proc.poll() is None:
            return self._proc.pid
        try:
            pid = int(self.pid_file.read_text().strip())
            os.kill(pid, 0)
            return pid
        except Exception:
            return None

    async def health(self, timeout: float = 3.0) -> bool:
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"X-Forwarded-For": "127.0.0.1"}) as c:
                r = await c.get(self.url + "/search", params={"q": "ping", "format": "json"})
                return r.status_code == 200 and "application/json" in r.headers.get("content-type", "").lower()
        except Exception as e:
            self.last_error = redact_secrets(str(e)[:200])
            return False

    async def ensure_running(self) -> bool:
        if await self.health():
            return True
        if not config.SEARXNG_AUTO_START or not self.is_local:
            return False
        if not (config.SEARXNG_HOME / "searx" / "webapp.py").exists() or not config.SEARXNG_SETTINGS.exists():
            self.last_error = "SearXNG source or settings file missing"
            return False
        env = os.environ.copy()
        env["SEARXNG_SETTINGS_PATH"] = str(config.SEARXNG_SETTINGS)
        env["SEARXNG_SECRET"] = secrets.token_hex(24)
        env["SEARXNG_BIND_ADDRESS"] = "127.0.0.1"
        env["SEARXNG_PORT"] = str(config.SEARXNG_PORT)
        env["SEARXNG_LIMITER"] = "0"
        env["PYTHONPATH"] = str(config.SEARXNG_HOME) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(config.PLAYWRIGHT_BROWSERS_PATH))
        log = config.LOG_DIR / "searxng.log"
        try:
            with open(log, "ab") as out:
                self._proc = subprocess.Popen(
                    [str(config.ROOT / ".venv" / "bin" / "python"), "-m", "searx.webapp"],
                    cwd=str(config.SEARXNG_HOME), env=env, stdout=out, stderr=out,
                    start_new_session=True,
                )
            self.pid_file.write_text(str(self._proc.pid))
        except Exception as e:
            self.last_error = redact_secrets(str(e)[:200])
            return False
        for _ in range(30):
            await asyncio.sleep(0.25)   # never block the loop while the search engine boots
            if await self.health(timeout=1.5):
                return True
        return await self.health(timeout=2.0)

    def stop(self) -> bool:
        pid = self._running_pid()
        if not pid:
            return False
        try:
            os.kill(pid, 15)
        except ProcessLookupError:
            pass
        self._proc = None
        self.pid_file.unlink(missing_ok=True)
        return True

    async def status(self) -> dict[str, Any]:
        ok = await self.health()
        return {"configured": True, "local": self.is_local, "url": self.url,
                "running": ok, "pid": self._running_pid() if ok else None,
                "auto_start": config.SEARXNG_AUTO_START,
                "last_error": redact_secrets(self.last_error) if not ok else ""}


searxng = SearXNGManager()
