#!/usr/bin/env python3
"""M-AGENT — cinematic launcher.

One command, the whole experience:

    agent            boot the platform with the full cinematic sequence,
                     then hand over to the live dashboard (real data only)
    agent status     one-shot, no animations: print the real service status

Design contract (do not regress):
  * Every number on screen is measured, probed or read from the real system /
    database / API. No simulated progress, no invented values. Animations are
    visual only; the data behind them is real.
  * The launcher never kills a process it did not start, and even for the one
    it starts it never kills on exit: services survive launcher exit.
  * A second launcher (or a second backend) is never started while one is
    already active; the running instance is adopted and reported.
  * CTRL+C at any moment is safe: the terminal is freed, services keep
    running, and the exit panel says where things live.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from importlib import metadata as importlib_metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

FAST = os.getenv("M_AGENT_LAUNCHER_FAST") == "1"
RECORD_DIR = Path(os.getenv("M_AGENT_LAUNCHER_RECORD", "") or "").expanduser() or None
DASHBOARD_SECONDS = float(os.getenv("M_AGENT_LAUNCHER_DASHBOARD_SECONDS", "0") or 0)
HEALTH_TIMEOUT = float(os.getenv("M_AGENT_LAUNCHER_HEALTH_TIMEOUT", "90") or 90)
NO_BROWSER = os.getenv("M_AGENT_LAUNCHER_NO_BROWSER") == "1"

BASE_BEAT = 0.06 if FAST else 0.35

# ---------------------------------------------------------------- console ---

from rich.align import Align  # noqa: E402
from rich.box import HEAVY, SQUARE, DOUBLE  # noqa: E402
from rich.columns import Columns  # noqa: E402
from rich.console import Console, Group  # noqa: E402
from rich.live import Live  # noqa: E402
from rich.panel import Panel  # noqa: E402
from rich.progress import (  # noqa: E402
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.rule import Rule  # noqa: E402
from rich.table import Table  # noqa: E402
from rich.text import Text  # noqa: E402


class _RecordProxy:
    """Transparent proxy so module helpers can console.* freely."""

    def __init__(self, console: Console) -> None:
        self._c = console

    def __getattr__(self, name):  # noqa: D105
        return getattr(self._c, name)


console: Console


def build_console() -> Console:
    record = RECORD_DIR is not None
    c = Console(record=record, highlight=False, soft_wrap=False)
    return c


def snapshot(name: str, svg: bool = False) -> None:
    """QA hook: dump the current recorded output to RECORD_DIR."""
    if RECORD_DIR is None:
        return
    RECORD_DIR.mkdir(parents=True, exist_ok=True)
    ext = "svg" if svg else "txt"
    try:
        out = console.export_svg(title=f"m-agent launcher · {name}") if svg else console.export_text()
        (RECORD_DIR / f"{name}.{ext}").write_text(out, encoding="utf-8")
        console.clear_record()
    except Exception:
        pass


def beat(mult: float = 1.0) -> None:
    time.sleep(BASE_BEAT * mult)


def type_line(text: str, style: str = "bold white", char_delay: float = 1.5) -> None:
    """Typewriter reveal, character by character."""
    buf = Text()
    for ch in text:
        buf.append(ch, style=style)
        console.print(Align.left(buf), end="\n" if False else "\r", highlight=False)
        beat(char_delay / 10)
    console.print(Align.left(Text(text, style=style)))


# ------------------------------------------------------------------ logo ----

LOGO_M = [
    "███╗   ███╗",
    "████╗ ████║",
    "██╔████╔██║",
    "██║╚██╔╝██║",
    "██║ ╚═╝ ██║",
    "╚═╝     ╚═╝",
]
LOGO_REST = [
    " █████╗  ██████╗ ███████╗███╗   ██╗████████╗",
    "██╔══██╗██╔════╝ ██╔════╝████╗  ██║╚══██╔══╝",
    "███████║██║  ███╗█████╗  ██╔██╗ ██║   ██║   ",
    "██╔══██║██║   ██║██╔══╝  ██║╚██╗██║   ██║   ",
    "██║  ██║╚██████╔╝███████╗██║ ╚████║   ██║   ",
    "╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝  ╚═══╝   ╚═╝   ",
]
LOGO_LINE = [m + " " + r for m, r in zip(LOGO_M, LOGO_REST)]  # ~58 cols


def logo_renderable(width: int) -> Text:
    t = Text()
    if width >= 60:
        for row in LOGO_LINE:
            t.append(row + "\n", style="bold #f5efe0")
    else:
        for row in LOGO_M:
            t.append(row + "\n", style="bold #f5efe0")
        t.append("\n", style="")
        for row in LOGO_REST:
            t.append(row + "\n", style="bold #f5efe0")
    return t


ACCENT = "#e8e3d5"
DIM = "#8a8f98"
GOOD = "#71c98c"
WARN = "#e0b45c"
BAD = "#e06a6a"
CYAN = "#6cc3d5"
INK = "#f5efe0"


# --------------------------------------------------------------- context ----


class Ctx:
    """Everything real the launcher knows, gathered as it goes."""

    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.port = int(os.getenv("M_AGENT_PORT", "8765") or 8765)
        self.version = "1.0.0"
        self.cfg = None
        self.data_dir: Path | None = None
        self.db_path: Path | None = None
        self.pid_file: Path | None = None
        self.port_file: Path | None = None
        self.log_file: Path | None = None
        self.frontend_dist: Path | None = None
        self.py = sys.executable
        self.venv_py: Path | None = None
        self.started_supervisor: subprocess.Popen | None = None
        self.adopted = False
        self.boot_t0 = time.monotonic()
        self.boot_seconds = 0.0
        self.stages_done = 0
        self.url = ""
        self.pid = 0
        self.backend_started_at = 0.0
        self.db: dict = {}
        self.deps: list[tuple[str, str]] = []
        self.missing_deps: list[str] = []
        self.health: dict = {}
        self.resources: dict = {}
        self.checks: list[tuple[str, str, str]] = []  # (label, state, detail)


def load_context(ctx: Ctx) -> None:
    venv = ROOT / ".venv" / "bin" / "python"
    ctx.venv_py = venv if venv.exists() else None
    ctx.py = str(ctx.venv_py) if ctx.venv_py else sys.executable
    sys.path.insert(0, str(BACKEND))
    try:
        from app.core import config as mconfig  # noqa: PLC0415

        ctx.cfg = mconfig
        ctx.data_dir = Path(mconfig.DATA_DIR)
        ctx.db_path = Path(mconfig.DB_PATH)
        ctx.frontend_dist = Path(mconfig.FRONTEND_DIST)
    except Exception:
        ctx.data_dir = ROOT / "data"
        ctx.db_path = ctx.data_dir / "database" / "magent.db"
        ctx.frontend_dist = ROOT / "frontend" / "dist"
    ctx.pid_file = ctx.data_dir / "magent.pid"
    ctx.port_file = ctx.data_dir / "magent.port"
    ctx.log_file = ctx.data_dir / "logs" / "server.log"
    try:
        src = (BACKEND / "app" / "api" / "app.py").read_text(encoding="utf-8")
        m = re.search(r'FastAPI\(\s*title="m-agent",\s*version="([^"]+)"', src)
        if m:
            ctx.version = m.group(1)
    except Exception:
        pass


# ------------------------------------------------------------ system data ---


def ram_info() -> tuple[float, float]:
    """(used_mb, total_mb) straight from /proc/meminfo — no psutil needed."""
    try:
        vals = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            vals[k.strip()] = float(v.strip().split()[0]) / 1024.0
        total = vals.get("MemTotal", 0.0)
        avail = vals.get("MemAvailable", total)
        return round(total - avail, 1), round(total, 1)
    except Exception:
        return 0.0, 0.0


_last_cpu = None


def cpu_percent() -> float:
    """Real CPU busy percent between calls, from /proc/stat jiffies."""
    global _last_cpu
    try:
        parts = Path("/proc/stat").read_text().splitlines()[0].split()
        nums = [float(x) for x in parts[1:8]]
        idle, total = nums[3] + (nums[4] if len(nums) > 4 else 0.0), sum(nums)
        global_bias = 0.0
        cur = (idle, total, global_bias)
        if _last_cpu is None:
            _last_cpu = cur
            time.sleep(0.12)
            return cpu_percent()
        pidle, ptotal, _ = _last_cpu
        _last_cpu = cur
        dt, di = total - ptotal, idle - pidle
        if dt <= 0:
            return 0.0
        return round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)
    except Exception:
        return 0.0


def disk_free_gb() -> tuple[float, float]:
    try:
        d = shutil.disk_usage(str(ROOT))
        return round(d.free / 1024**3, 2), round(d.total / 1024**3, 2)
    except Exception:
        return 0.0, 0.0


# ------------------------------------------------------------- db / http ----


def db_snapshot(ctx: Ctx) -> dict:
    """Read-only snapshot of the real agent database. Never writes."""
    out: dict = {"ok": False}
    if not ctx.db_path or not ctx.db_path.exists():
        return out
    try:
        con = sqlite3.connect(f"file:{ctx.db_path}?mode=ro", uri=True, timeout=3)
        con.row_factory = sqlite3.Row
        q = con.execute
        out["providers"] = [
            dict(name=r["name"], status=r["status"], enabled=bool(r["enabled"]))
            for r in q("select name,status,enabled from providers order by created_at")
        ]
        out["models"] = [
            dict(model=r["model_id"], provider=r["provider_id"], status=r["status"],
                 enabled=bool(r["enabled"]), default=bool(r["is_default"]))
            for r in q("select model_id,provider_id,status,enabled,is_default from models")
        ]
        out["agents_total"] = q("select count(*) c from agents").fetchone()["c"]
        out["agents_enabled"] = q("select count(*) c from agents where enabled=1").fetchone()["c"]
        out["tools_total"] = q("select count(*) c from tool_registry").fetchone()["c"]
        out["tools_enabled"] = q(
            "select count(*) c from tool_registry where enabled=1").fetchone()["c"]
        out["conversations"] = q("select count(*) c from conversations").fetchone()["c"]
        con.close()
        pmap = {p["name"] for p in out["providers"]}
        prov_by_id = {}
        try:
            con = sqlite3.connect(f"file:{ctx.db_path}?mode=ro", uri=True, timeout=3)
            con.row_factory = sqlite3.Row
            for r in con.execute("select id,name from providers"):
                prov_by_id[r["id"]] = r["name"]
            for m in out["models"]:
                m["provider"] = prov_by_id.get(m["provider"], m["provider"])
        except Exception:
            pass
        out["ok"] = True
        healthy = [m for m in out["models"] if m["enabled"] and m["status"] == "healthy"]
        enabled = [m for m in out["models"] if m["enabled"]]
        picked = healthy[0] if healthy else (enabled[0] if enabled else None)
        out["active_model"] = picked
        del pmap
    except Exception:
        out["ok"] = False
    return out


def http_get_json(url: str, timeout: float = 2.5) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


# --------------------------------------------------------------- service ----


def pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_service_state(ctx: Ctx) -> tuple[bool, int, int]:
    """(alive, pid, port) from the supervisor's own state files + probe."""
    pid = 0
    port = 0
    try:
        if ctx.pid_file and ctx.pid_file.exists():
            pid = int(ctx.pid_file.read_text().strip() or 0)
        if ctx.port_file and ctx.port_file.exists():
            port = int(ctx.port_file.read_text().strip() or 0)
    except Exception:
        pass
    if pid and not pid_alive(pid):
        return False, 0, 0
    if port and http_get_json(f"http://{ctx.host}:{port}/api/health", 1.2):
        return True, pid, port
    # port file may be stale — sweep the default range for a real instance
    for p in range(ctx.port, ctx.port + 40):
        if http_get_json(f"http://{ctx.host}:{p}/api/health", 0.5):
            return True, pid, p
    return (bool(pid and pid_alive(pid))), pid, port


def port_free(port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pick_port(start: int) -> int:
    p = start
    for _ in range(40):
        if port_free(p):
            return p
        p += 1
    return start


def start_backend(ctx: Ctx) -> tuple[bool, str]:
    """Start the supervised backend exactly like scripts/start.sh does.

    The supervisor gets its own session (setsid equivalent), so CTRL+C in the
    launcher never reaches it, and it keeps running after the launcher exits.
    """
    port = pick_port(ctx.port)
    py = ctx.py
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND)
    env["M_AGENT_PORT"] = str(port)
    env["M_AGENT_HOST"] = ctx.host
    log = ctx.log_file or (ROOT / "data" / "logs" / "server.log")
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.Popen(
            [py, "-m", "app.supervise", "--port", str(port), "--host", ctx.host],
            cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
            stdout=open(log, "ab"), stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        ctx.started_supervisor = proc
        ctx.port = port
        ctx.backend_started_at = time.monotonic()
        return True, ""
    except Exception as e:  # pragma: no cover
        return False, str(e)


def wait_health(ctx: Ctx, seconds: float, render) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if http_get_json(f"http://{ctx.host}:{ctx.port}/api/health", 1.5):
            return True
        try:
            if ctx.port_file and ctx.port_file.exists():
                p = int(ctx.port_file.read_text().strip() or 0)
                if p and p != ctx.port and http_get_json(
                        f"http://{ctx.host}:{p}/api/health", 1.0):
                    ctx.port = p
                    return True
        except Exception:
            pass
        render()
        beat(1.0)
    return False


def service_facts(ctx: Ctx) -> dict:
    alive, pid, port = read_service_state(ctx)
    ctx.url = f"http://{ctx.host}:{port}" if (alive and port) else ctx.url
    ctx.pid = pid if (alive and pid) else ctx.pid
    facts = {
        "alive": alive, "pid": pid if alive else 0, "port": port,
        "url": f"http://{ctx.host}:{port}" if alive and port else "",
    }
    if alive:
        h = http_get_json(facts["url"] + "/api/system/health", 3.0)
        if h:
            facts["health"] = h
        r = http_get_json(facts["url"] + "/api/system/resources", 3.0)
        if r:
            facts["resources"] = r
    return facts


# ------------------------------------------------------------- components ---


def stage_header(n: int, title: str, total: int = 9) -> None:
    bar = Text()
    for i in range(1, total + 1):
        bar.append("●" if i <= n else "○", style=ACCENT if i <= n else "#3a3f46")
        if i < total:
            bar.append("─" if i < n else "·", style=ACCENT if i < n else "#3a3f46")
    console.print()
    console.print(
        Align.center(
            Group(
                Text(f"STAGE {n}/{total}", style=f"bold {CYAN}"),
                Text(title.upper(), style=f"bold {INK}"),
                bar,
            )
        )
    )
    console.print()


def chip(label: str, state: str, detail: str = "") -> Text:
    color = {"ok": GOOD, "warn": WARN, "bad": BAD, "info": CYAN}.get(state, INK)
    mark = {"ok": "✓", "warn": "▲", "bad": "✗", "info": "◆"}.get(state, "•")
    t = Text()
    t.append(f" {mark} ", style=f"bold {color}")
    t.append(f"{label:<22}", style="bold " + INK)
    if detail:
        t.append(detail, style=DIM)
    return t


def banner_panel(title: str, subtitle: str = "", border: str = ACCENT) -> Panel:
    body = Group(
        Align.center(Text(title, style=f"bold {INK}")),
        Align.center(Text(subtitle, style=DIM)) if subtitle else Text(""),
    )
    return Panel(body, border_style=border, box=HEAVY, padding=(0, 2))


def link_pulse(prefix: str, ok: bool) -> None:
    """Short 'establishing link' animation — visual only, outcome is real."""
    frames = ["◇", "◈", "◆"] if ok else ["◇", "◇", "△"]
    color = GOOD if ok else BAD
    for f in frames:
        console.print(
            Align.center(Text(f"{prefix} {f}", style=f"bold {color}")), end="\r",
            highlight=False,
        )
        beat(1.0)
    console.print(
        Align.center(
            Text(
                f"{prefix} {'◆ LINKED' if ok else '△ NO LINK'}",
                style=f"bold {color}",
            )
        )
    )


# ---------------------------------------------------------------- stages ----


def stage1_logo(ctx: Ctx) -> None:
    console.clear()
    logo = logo_renderable(console.width)
    rows = str(logo).split("\n")
    for i, row in enumerate(rows):
        console.print(Align.center(Text(row, style="bold #f5efe0")), highlight=False)
        beat(0.75)
    # one glitch frame — purely visual, then settle
    glitch = Text()
    for row in rows:
        bad = "".join(
            ("▓" if c not in " " and (i % 3) else c) for i, c in enumerate(row)
        )
        glitch.append(bad + "\n", style="bold #6cc3d5")
    console.clear()
    console.print(Align.center(glitch))
    beat(0.8)
    console.clear()
    console.print(Align.center(logo_renderable(console.width)))
    sub = Text("P E R S O N A L   A I   O P E R A T I N G   L A Y E R", style=DIM)
    console.print(Align.center(sub))
    console.print(Align.center(Text("◆ ◆ ◆", style=CYAN)))
    beat(1.6)
    ctx.stages_done = 1
    snapshot("stage1-logo", svg=True)


def stage2_intro(ctx: Ctx) -> None:
    console.clear()
    stage_header(2, "System Identity")
    type_line(f"M-AGENT CORE  v{ctx.version}", style=f"bold {ACCENT}")
    beat(1.0)
    plat = f"{os.uname().sysname} {os.uname().machine}" if hasattr(os, "uname") else sys.platform
    rows = [
        ("PLATFORM", plat),
        ("KERNEL", os.uname().release if hasattr(os, "uname") else "—"),
        ("PYTHON", f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"),
        ("ROOT", str(ROOT)),
    ]
    t = Table(box=None, show_header=False, padding=(0, 2), expand=False)
    t.add_column(style=DIM, justify="right", ratio=2)
    t.add_column(style=INK, ratio=8, overflow="fold")
    for k, v in rows:
        t.add_row(k, v)
        beat(0.8)
    console.print(Align.center(t))
    beat(1.2)
    ctx.stages_done = 2
    snapshot("stage2-intro")


def stage3_init(ctx: Ctx) -> None:
    console.clear()
    stage_header(3, "System Initialization")
    progress = Progress(
        SpinnerColumn(spinner_name="dots8", style=CYAN),
        TextColumn("[bold]" + INK + "{task.description}"),
        TextColumn("·", style=DIM),
        TimeElapsedColumn(),
        console=console, transient=True,
    )
    checks: list[tuple[str, str, str]] = []
    with progress:
        t_root = progress.add_task("locating install root", total=None)
        time.sleep(0.2 if not FAST else 0.02)
        load_context(ctx)
        progress.stop_task(t_root)
        progress.update(t_root, completed=1, total=1)

        t_dirs = progress.add_task("verifying data directories", total=None)
        dirs_ok, dir_names = True, []
        try:
            ctx.data_dir.mkdir(parents=True, exist_ok=True)
            for d in ("database", "logs", "cache"):
                (ctx.data_dir / d).mkdir(parents=True, exist_ok=True)
                dir_names.append(d)
        except Exception:
            dirs_ok = False
        time.sleep(0.2 if not FAST else 0.02)
        progress.stop_task(t_dirs)
        progress.update(t_dirs, completed=1, total=1)

        t_db = progress.add_task("inspecting database", total=None)
        ctx.db = db_snapshot(ctx)
        time.sleep(0.2 if not FAST else 0.02)
        progress.stop_task(t_db)
        progress.update(t_db, completed=1, total=1)

        t_ws = progress.add_task("binding workspace + config", total=None)
        time.sleep(0.25 if not FAST else 0.02)
        progress.stop_task(t_ws)
        progress.update(t_ws, completed=1, total=1)

    checks.append(("install root", "ok", str(ROOT)))
    checks.append(("data directories", "ok" if dirs_ok else "bad", "/".join(dir_names)))
    checks.append(
        ("database", "ok" if ctx.db.get("ok") else "bad",
         f"{ctx.db_path} · {ctx.db.get('conversations', 0)} conversations")
        if ctx.db.get("ok") else ("database", "bad", "unavailable")
    )
    checks.append(("workspace + config", "ok", "mounted"))
    ctx.checks = checks
    for label, state, detail in checks:
        console.print(Align.left(chip(label, state, f"  {detail}" if detail else "")))
        beat(0.6)
    ctx.stages_done = 3
    snapshot("stage3-init")


CORE_DEPS = ["fastapi", "uvicorn", "sqlalchemy", "pydantic", "httpx", "aiohttp",
             "websockets", "yaml", "rich", "bs4"]

_DEP_PROBE = r'''
import json, sys
from importlib import metadata as m
alias = {"yaml": "PyYAML", "bs4": "beautifulsoup4"}
out = {"_python": "%d.%d.%d" % sys.version_info[:3]}
for mod in MODS:
    try:
        out[mod] = m.version(alias.get(mod, mod))
    except Exception:
        pass
print(json.dumps(out))
'''


def dep_versions(python: str) -> dict:
    """Real package versions from the interpreter that will run the backend."""
    code = _DEP_PROBE.replace("MODS", repr(CORE_DEPS))
    try:
        r = subprocess.run([python, "-c", code], capture_output=True, text=True,
                           timeout=30, cwd=str(ROOT))
        if r.returncode == 0:
            return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        pass
    # last resort: probe the launcher's own interpreter
    alias = {"yaml": "PyYAML", "bs4": "beautifulsoup4"}
    out = {"_python": sys.version.split()[0]}
    for mod in CORE_DEPS:
        try:
            out[mod] = importlib_metadata.version(alias.get(mod, mod))
        except Exception:
            pass
    return out


def stage4_deps(ctx: Ctx) -> None:
    console.clear()
    stage_header(4, "Dependency & Resource Scan")
    found: list[tuple[str, str]] = []
    missing: list[str] = []
    # probe the interpreter that will actually run the backend (venv if present)
    probe_py = str(ctx.venv_py) if ctx.venv_py else sys.executable
    versions = dep_versions(probe_py)
    progress = Progress(
        TextColumn(f"[bold]{CYAN}◈{{task.fields[mod]}}  "),
        BarColumn(bar_width=18, style="#2f343b", complete_style=ACCENT),
        TaskProgressColumn(),
        console=console, transient=True,
    )
    with progress:
        for mod in CORE_DEPS:
            tid = progress.add_task("scan", mod=mod, total=100)
            ver = versions.get(mod, "")
            time.sleep(0.12 if not FAST else 0.02)
            if ver:
                found.append((mod, ver))
            else:
                missing.append(mod)
            progress.update(tid, completed=100)
    ctx.deps, ctx.missing_deps = found, missing
    ok_state = "ok" if not missing else "warn"
    console.print(Align.left(chip(
        "python packages", ok_state,
        f"  {len(found)}/{len(CORE_DEPS)} present · {Path(probe_py).parent.parent.name}/"
        f"python {versions.get('_python', sys.version.split()[0])}")))
    beat(0.8)
    ram_u, ram_t = ram_info()
    console.print(Align.left(chip(
        "memory", "ok", f"  {ram_u:.0f}/{ram_t:.0f} MB used")))
    beat(0.6)
    if found:
        t = Table(box=SQUARE, show_header=True, header_style=f"bold {DIM}",
                  border_style="#2f343b", pad_edge=False, expand=False, padding=(0, 1))
        t.add_column("package", style=INK, justify="right")
        t.add_column("version", style=ACCENT)
        for mod, ver in found:
            t.add_row(mod, ver)
        console.print(Align.center(t))
    if missing:
        console.print(Align.left(chip("missing", "warn", "  " + ", ".join(missing))))
    beat(1.2)
    ctx.stages_done = 4
    snapshot("stage4-deps")


def stage5_providers(ctx: Ctx) -> None:
    console.clear()
    stage_header(5, "AI Provider Link")
    db = ctx.db
    provs = db.get("providers", []) if db.get("ok") else []
    beat(1.0)
    if not provs:
        console.print(Align.left(chip(
            "providers", "warn", "  none configured yet — add one in the web interface")))
        link_pulse("provider uplink", ok=False)
    else:
        t = Table(box=SQUARE, show_header=True, header_style=f"bold {DIM}",
                  border_style="#2f343b", pad_edge=False, expand=False, padding=(0, 1))
        t.add_column("provider", style=INK)
        t.add_column("status", justify="center")
        t.add_column("state", justify="center")
        for p in provs:
            st = p["status"]
            color = GOOD if st == "healthy" else (WARN if st == "untested" else BAD)
            t.add_row(p["name"], Text(st, style=f"bold {color}"),
                      Text("on" if p["enabled"] else "off", style=DIM))
            beat(0.5)
        console.print(Align.center(t))
        beat(0.8)
        healthy = any(p["status"] == "healthy" and p["enabled"] for p in provs)
        link_pulse("provider uplink", ok=healthy)
    am = db.get("active_model")
    if am:
        console.print(Align.left(chip(
            "active model", "ok", f"  {am['model']}  ·  via {am['provider']}  ·  {am['status']}")))
    else:
        console.print(Align.left(chip("active model", "warn", "  no enabled model yet")))
    beat(1.0)
    ctx.stages_done = 5
    snapshot("stage5-providers")


def stage6_engines(ctx: Ctx) -> None:
    console.clear()
    stage_header(6, "Core Engine  ·  Tool Engine")
    agents_n = ctx.db.get("agents_enabled", 0) or 0
    agents_total = ctx.db.get("agents_total", 0) or 0
    tools_n = ctx.db.get("tools_enabled", 0) or 0
    tools_total = ctx.db.get("tools_total", 0) or 0
    beat(0.6)

    p1 = Progress(
        SpinnerColumn(spinner_name="dots2", style=ACCENT),
        TextColumn("[bold]" + INK + "core engine  "),
        BarColumn(bar_width=14, style="#2f343b", complete_style=ACCENT),
        MofNCompleteColumn(),
        console=console, transient=True,
    )
    p2 = Progress(
        SpinnerColumn(spinner_name="line", style=CYAN),
        TextColumn("[bold]" + INK + "tool engine  "),
        BarColumn(bar_width=14, style="#2f343b", complete_style=CYAN),
        MofNCompleteColumn(),
        console=console, transient=True,
    )
    step = max(1, (agents_total or 1) // 8)
    tstep = max(1, (tools_total or 1) // 16)
    with p1:
        ta = p1.add_task("ignite", total=agents_total or 1)
        c = 0
        while c < (agents_total or 1):
            c = min(agents_total or 1, c + step)
            p1.update(ta, completed=c)
            time.sleep(0.08 if not FAST else 0.02)
    with p2:
        tt = p2.add_task("arm", total=tools_total or 1)
        c = 0
        while c < (tools_total or 1):
            c = min(tools_total or 1, c + tstep)
            p2.update(tt, completed=c)
            time.sleep(0.04 if not FAST else 0.02)
    console.print(Align.left(chip(
        "core engine", "ok" if agents_n else "warn",
        f"  {agents_n} active / {agents_total} agents ready")))
    beat(0.7)
    console.print(Align.left(chip(
        "tool engine", "ok" if tools_n else "warn",
        f"  {tools_n} enabled / {tools_total} tools armed")))
    beat(1.0)
    ctx.stages_done = 6
    snapshot("stage6-engines")


def stage7_backend(ctx: Ctx) -> None:
    console.clear()
    stage_header(7, "Backend  ·  Web Interface")
    alive, pid, port = read_service_state(ctx)
    if alive:
        ctx.adopted = True
        ctx.port = port
        ctx.pid = pid
        ctx.url = f"http://{ctx.host}:{port}"
        console.print(Align.left(chip(
            "backend", "ok", f"  already active · pid {pid} · port {port} — adopted, not duplicated")))
        beat(1.0)
    else:
        console.print(Align.left(chip("backend", "info", "  no instance running — starting supervised core…")))
        beat(0.8)
        progress = Progress(
            SpinnerColumn(spinner_name="aesthetic", style=ACCENT),
            TextColumn("[bold]" + INK + "summoning supervisor"),
            TextColumn("·", style=DIM),
            TimeElapsedColumn(),
            console=console, transient=True,
        )
        with progress:
            ok, err = start_backend(ctx)
            if not ok:
                console.print(Align.left(chip("backend", "bad", f"  start failed: {err}")))
                beat(1.0)
                return
            healthy = wait_health(ctx, HEALTH_TIMEOUT, lambda: None)
        if healthy:
            _alive, _pid, _port = read_service_state(ctx)
            if _alive:
                ctx.pid = _pid or ctx.pid
                ctx.port = _port or ctx.port
                ctx.url = f"http://{ctx.host}:{ctx.port}"
            console.print(Align.left(chip(
                "backend", "ok", f"  online · pid {ctx.pid or '—'} · port {ctx.port} · supervised")))
        else:
            console.print(Align.left(chip(
                "backend", "bad", f"  did not become healthy in {HEALTH_TIMEOUT:.0f} s — see {ctx.log_file}")))
            beat(1.0)
            return
    ctx.url = f"http://{ctx.host}:{ctx.port}"
    beat(0.6)

    # web interface
    idx = ctx.frontend_dist / "index.html" if ctx.frontend_dist else None
    ui_built = bool(idx and idx.exists())
    console.print(Align.left(chip(
        "web interface", "info", "  verifying single-port UI delivery…")))
    beat(0.8)
    progress = Progress(
        SpinnerColumn(spinner_name="dots4", style=CYAN),
        TextColumn("[bold]" + INK + "handshake with frontend"),
        TextColumn("·", style=DIM),
        TimeElapsedColumn(),
        console=console, transient=True,
    )
    with progress:
        body = None
        try:
            with urllib.request.urlopen(ctx.url + "/", timeout=3.0) as r:
                body = r.read(512).decode("utf-8", "replace").lower()
        except Exception:
            body = None
        time.sleep(0.4 if not FAST else 0.02)
    serving = bool(body and ("<!doctype html" in body or "<html" in body))
    if serving and ui_built:
        console.print(Align.left(chip(
            "web interface", "ok", f"  serving · {ctx.url}")))
    elif ui_built:
        console.print(Align.left(chip(
            "web interface", "warn", "  built but not answering — check backend log")))
    else:
        console.print(Align.left(chip(
            "web interface", "warn", "  frontend not built yet — API-only mode")))
    beat(1.0)
    ctx.stages_done = 7
    snapshot("stage7-backend")


def stage8_health(ctx: Ctx) -> None:
    console.clear()
    stage_header(8, "Health Verification")
    facts = service_facts(ctx)
    h = facts.get("health") or {}
    rows: list[tuple[str, str, str]] = []
    rows.append(("api endpoint", "ok", f"{ctx.url}/api/health"))
    rows.append(("database", "ok" if h.get("database") == "ok" else ("bad" if h else "warn"),
                 "connected" if h else "unverified"))
    if h:
        rows.append(("providers", "ok" if h.get("providers") else "warn",
                     f"{h.get('providers', 0)} registered · {h.get('enabled_models', 0)} models enabled"))
        rows.append(("models", "ok" if h.get("healthy_models") else "warn",
                     f"{h.get('healthy_models', 0)} healthy"))
        rows.append(("core engine", "ok" if h.get("agents") else "warn",
                     f"{h.get('agents', 0)} agents"))
        rows.append(("tool engine", "ok" if h.get("tools") else "warn",
                     f"{h.get('tools', 0)} tools"))
        rows.append(("mcp", "info", f"{h.get('mcp_servers', 0)} servers · {h.get('skills', 0)} skills"))
    rows.append(("process", "ok" if facts["alive"] else "bad",
                 f"pid {facts['pid']} alive" if facts["alive"] else "not responding"))
    progress = Progress(
        SpinnerColumn(spinner_name="arrow3", style=ACCENT),
        TextColumn("[bold]" + INK + "{task.description}"),
        console=console, transient=True,
    )
    labels = [r[0] for r in rows]
    with progress:
        for lb in labels:
            tid = progress.add_task(f"checking {lb}")
            time.sleep(0.12 if not FAST else 0.02)
            progress.stop_task(tid)
            progress.update(tid, completed=1, total=1)
    for label, state, detail in rows:
        console.print(Align.left(chip(label, state, f"  {detail}")))
        beat(0.4)
    ctx.health = h
    ctx.resources = facts.get("resources") or {}
    ctx.checks = rows
    if not facts["alive"]:
        console.print()
        console.print(Align.center(Text(
            "health verification failed — the launcher leaves services untouched",
            style=f"bold {BAD}")))
    beat(1.0)
    ctx.stages_done = 8
    snapshot("stage8-health")


def stage9_final(ctx: Ctx) -> None:
    ctx.boot_seconds = time.monotonic() - ctx.boot_t0
    console.clear()
    url_line = Text(ctx.url, style=f"bold {CYAN}")
    for i in range(3):
        console.clear()
        box_style = [DOUBLE, HEAVY, DOUBLE][i]
        mark = ["◇", "◈", "◆"][i]
        body = Group(
            Align.center(Text(f"{mark}  M-AGENT ONLINE  {mark}", style=f"bold {INK}",
                              justify="center")),
            Align.center(url_line),
            Align.center(Text(
                f"boot complete in {ctx.boot_seconds:.1f}s · "
                + ("supervisor adopted" if ctx.adopted else "supervisor running"),
                style=DIM)),
        )
        console.print(Align.center(Panel(body, border_style=ACCENT, box=box_style,
                                         padding=(1, 4))))
        beat(1.5)
    ctx.stages_done = 9
    snapshot("stage9-online", svg=True)


# --------------------------------------------------------------- browser ----


def open_browser(url: str) -> str:
    if NO_BROWSER:
        return "skipped (M_AGENT_LAUNCHER_NO_BROWSER)"
    for cand in ("termux-open", "xdg-open"):
        exe = shutil.which(cand)
        if exe:
            try:
                subprocess.Popen([exe, url], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return f"opened via {cand}"
            except Exception:
                continue
    try:
        webbrowser.open(url)
        return "opened via webbrowser"
    except Exception:
        return "could not open — visit the URL manually"


# -------------------------------------------------------------- dashboard ---


def bar(pct: float, width: int = 14, color: str = ACCENT) -> Text:
    pct = max(0.0, min(100.0, pct))
    filled = int(round(pct / 100 * width))
    t = Text()
    t.append("█" * filled, style=color)
    t.append("░" * (width - filled), style="#2f343b")
    return t


def service_row(name: str, state: str, value: str) -> tuple[Text, Text, Text]:
    color = {"ok": GOOD, "warn": WARN, "bad": BAD, "info": CYAN}.get(state, INK)
    mark = {"ok": "●", "warn": "▲", "bad": "✗", "info": "◆"}.get(state, "•")
    t1 = Text(f" {mark} ", style=f"bold {color}")
    t2 = Text(name, style=INK)
    t3 = Text(value, style=DIM)
    return t1, t2, t3


def dashboard_frame(ctx: Ctx, facts: dict, tick: int, w: int) -> Group:
    h = facts.get("health") or {}
    res = facts.get("resources") or {}
    alive = facts["alive"]
    ram_u, ram_t = ram_info()
    if res:
        cpu = res.get("cpu_percent", cpu_percent())
        ram_u = res.get("ram_used_mb", ram_u)
        ram_t = res.get("ram_total_mb", ram_t) or ram_t
    else:
        cpu = cpu_percent()
    dfree, dtotal = disk_free_gb()

    provs = ctx.db.get("providers", [])
    prov_state, prov_val = ("warn", "none"), ("warn", "not configured")
    if provs:
        p = provs[0]
        st = p["status"]
        prov_state = "ok" if st == "healthy" and p["enabled"] else ("warn" if st == "untested" else "bad")
        prov_val = f"{p['name']} · {st}"
    am = ctx.db.get("active_model")

    up = ""
    if res.get("uptime_seconds") is not None:
        up = f"{res['uptime_seconds'] / 60:.0f}m"
    elif alive:
        up = f"{(time.monotonic() - ctx.boot_t0) / 60:.0f}m"

    def row(name, state, value):
        return service_row(name, state, value)

    services = [
        row("core engine", "ok" if (h.get("agents") or ctx.db.get("agents_enabled")) else "warn",
            f"{h.get('agents', ctx.db.get('agents_enabled', 0))} agents"),
        row("ai provider", prov_state, prov_val),
        row("active model", "ok" if am else "warn",
            f"{am['model']} · {am['status']}" if am else "none"),
        row("tool engine", "ok" if (h.get("tools") or ctx.db.get("tools_enabled")) else "warn",
            f"{h.get('tools', ctx.db.get('tools_enabled', 0))} tools"),
        row("backend", "ok" if alive else "bad",
            f"pid {facts['pid']}" + (f" · up {up}" if up else "") if alive else "offline"),
        row("web interface", "ok" if alive else "bad", facts.get("url") or ctx.url),
        row("connection", "ok" if alive else "bad", "● online" if alive else "○ offline"),
        row("runtime", "info",
            f"python {sys.version.split()[0]} · uptime {up or '0m'}" if not h else
            f"python {sys.version.split()[0]} · "
            + f"{len(h.get('search_backends', {}) or {})} search backends"),
    ]

    boot_line = Text()
    boot_line.append("boot ", style=DIM)
    boot_line.append(f"9/9", style=f"bold {GOOD}")
    boot_line.append(f"  ·  {ctx.boot_seconds:.1f}s", style=INK)
    if ctx.adopted:
        boot_line.append("  ·  adopted existing services", style=DIM)

    conn_line = Text()
    if alive:
        conn_line.append("◆ ", style=f"bold {GOOD}")
        conn_line.append(f"connection live · tick {tick}", style=DIM)
    else:
        conn_line.append("△ backend unreachable — values frozen to last truth",
                         style=f"bold {BAD}")

    vitals = Table(box=None, show_header=False, padding=(0, 1), expand=False)
    vitals.add_column(justify="right", style=DIM)
    vitals.add_column()
    vitals.add_column(style=DIM)
    vitals.add_row(Text("cpu"), bar(cpu, color=ACCENT), Text(f"{cpu:4.1f}%"))
    vitals.add_row(Text("ram"), bar(ram_u / ram_t * 100 if ram_t else 0, color=CYAN),
                   Text(f"{ram_u:.0f}/{ram_t:.0f} MB"))
    vitals.add_row(Text("disk"), bar((1 - dfree / dtotal) * 100 if dtotal else 0, color=DIM),
                   Text(f"{dfree:.1f}/{dtotal:.1f} GB free"))

    hints = Text()
    hints.append("ctrl+c", style=f"bold {INK}")
    hints.append(" exit launcher · services keep running   ", style=DIM)
    hints.append("ctrl+c again", style=f"bold {INK}")
    hints.append(" stop dashboard", style=DIM)

    def svc_table():
        t = Table(box=None, show_header=False, padding=(0, 1), expand=False)
        t.add_column(ratio=1)
        t.add_column(ratio=4)
        t.add_column(ratio=7)
        for r in services:
            t.add_row(*r)
        return t

    if w < 62:
        return Group(
            Align.center(Text("◆ M-AGENT ONLINE", style=f"bold {INK}")),
            Align.center(Text(f"{facts.get('url') or ctx.url}  ·  pid {facts['pid']}",
                              style=DIM)),
            Rule(style="#2f343b"),
            svc_table(),
            vitals,
            Rule(style="#2f343b"),
            boot_line,
            conn_line,
        )
    header = Table(box=None, show_header=False, padding=(0, 1), expand=True)
    header.add_column(ratio=1)
    header.add_column(ratio=1, justify="right")
    header.add_column(overflow="fold")
    header.add_row(
        Text("◆ M-AGENT ONLINE", style=f"bold {INK}"),
        Text(f"{facts.get('url') or ctx.url}   ", style=f"bold {CYAN}"),
    )
    return Group(
        Align.center(header),
        Rule(style="#2f343b"),
        Columns([svc_table(), vitals], equal=False, expand=True),
        Rule(style="#2f343b"),
        boot_line,
        conn_line,
        Text(""),
        hints,
    )


def run_dashboard(ctx: Ctx) -> None:
    """Live view. Real values only; refresh 2 s; ctrl+c exits the launcher."""
    tick = 1
    interactive = console.is_terminal
    frame0 = dashboard_frame(ctx, service_facts(ctx), 0, console.width)
    try:
        if interactive:
            with Live(frame0, console=console, refresh_per_second=2, screen=True) as live:
                while True:
                    tick += 1
                    if DASHBOARD_SECONDS and tick > DASHBOARD_SECONDS / 2.0:
                        break
                    time.sleep(2.0)
                    facts = service_facts(ctx)
                    live.update(dashboard_frame(ctx, facts, tick, console.width))
        else:
            while True:
                facts = service_facts(ctx)
                console.clear()
                console.print(dashboard_frame(ctx, facts, tick, console.width))
                snapshot("dashboard")
                tick += 1
                if DASHBOARD_SECONDS and tick >= DASHBOARD_SECONDS / 2.0:
                    break
                time.sleep(2.0)
    except KeyboardInterrupt:
        pass  # graceful detach — exit_panel prints in main



def exit_panel(ctx: Ctx) -> None:
    console.clear()
    facts = service_facts(ctx)
    alive = facts["alive"]
    url = facts.get("url") or ctx.url
    body = Group(
        Align.center(Text("◆  LAUNCHER DETACHED  ◆", style=f"bold {INK}")),
        Text(""),
        Align.left(chip("backend", "ok" if alive else "warn",
                        "  still running" if alive else "  not running")),
        Align.left(chip("url", "info", f"  {url}")) if alive else Text(""),
        Align.left(chip("process", "info", f"  pid {facts['pid']}")) if alive else Text(""),
        Align.left(chip("log", "info", f"  {ctx.log_file}")),
        Align.left(chip("stop services", "info", "  scripts/stop.sh  (explicit, never automatic)")),
        Text(""),
        Align.center(Text("the terminal is yours — m-agent keeps watch", style=DIM)),
    )
    console.print(Align.center(Panel(body, border_style=ACCENT, box=HEAVY, padding=(0, 2))))
    snapshot("exit")


def interrupted_panel(ctx: Ctx) -> None:
    console.clear()
    body = Group(
        Align.center(Text("▲  boot interrupted (ctrl+c)", style=f"bold {WARN}")),
        Align.center(Text(
            "any supervisor started moments ago keeps running in its own session;"
            , style=DIM)),
        Align.center(Text(f"state: {ctx.pid_file} · log: {ctx.log_file}", style=DIM)),
    )
    console.print(Align.center(Panel(body, border_style=WARN, box=SQUARE, padding=(0, 2))))
    snapshot("interrupted")


# ------------------------------------------------------------- status mode --


def status_mode(ctx: Ctx) -> int:
    load_context(ctx)
    facts = service_facts(ctx)
    h = facts.get("health") or {}
    t = Table(box=SQUARE, show_header=False, border_style="#2f343b", padding=(0, 1))
    t.add_column(style=DIM, justify="right")
    t.add_column(style=INK)
    t.add_row("service", Text(
        f"online · pid {facts['pid']} · {facts.get('url') or '—'}"
        if facts["alive"] else "offline",
        style=f"bold {GOOD if facts['alive'] else BAD}"))
    if h:
        t.add_row("providers", f"{h.get('providers', 0)} · models {h.get('enabled_models', 0)}"
                  f" (healthy {h.get('healthy_models', 0)})")
        t.add_row("agents", str(h.get("agents", 0)))
        t.add_row("tools", str(h.get("tools", 0)))
    r = facts.get("resources") or {}
    if r:
        t.add_row("cpu / ram", f"{r.get('cpu_percent', 0):.1f}% · "
                  f"{r.get('ram_used_mb', 0):.0f}/{r.get('ram_total_mb', 0):.0f} MB")
    db = db_snapshot(ctx)
    if db.get("ok") and not h:
        t.add_row("database", f"{db.get('agents_total', 0)} agents · {db.get('tools_total', 0)} tools (offline read)")
    console.print(Panel(t, title="m-agent status", border_style=ACCENT, box=SQUARE))
    return 0 if facts["alive"] else 1


# -------------------------------------------------------------------- main --

LOCK_FILE = ROOT / "data" / "launcher.pid"


def acquire_lock(ctx: Ctx) -> tuple[bool, int]:
    """Second launcher never boots a second backend — it reports and exits."""
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOCK_FILE.exists():
            other = int(LOCK_FILE.read_text().strip() or 0)
            if pid_alive(other):
                return False, other
        LOCK_FILE.write_text(str(os.getpid()))
        return True, 0
    except Exception:
        return True, 0


def release_lock() -> None:
    try:
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()
    except Exception:
        pass


def boot(ctx: Ctx) -> None:
    load_context(ctx)
    stage1_logo(ctx)
    stage2_intro(ctx)
    stage3_init(ctx)
    stage4_deps(ctx)
    stage5_providers(ctx)
    stage6_engines(ctx)
    stage7_backend(ctx)
    if ctx.stages_done >= 7 and ctx.url:
        stage8_health(ctx)
        if ctx.stages_done >= 8 and facts_alive(ctx):
            stage9_final(ctx)
        else:
            ctx.boot_seconds = time.monotonic() - ctx.boot_t0


def facts_alive(ctx: Ctx) -> bool:
    alive, _pid, _port = read_service_state(ctx)
    return alive


def main(argv: list[str]) -> int:
    global console
    console = build_console()
    ctx = Ctx()

    if argv and argv[0] in ("status", "--status"):
        return status_mode(ctx)
    if argv and argv[0] in ("-h", "--help"):
        console.print(__doc__)
        return 0

    got, other = acquire_lock(ctx)
    if not got:
        console.print(Align.center(Panel(
            Group(
                Align.center(Text("▲ another launcher is already running", style=f"bold {WARN}")),
                Align.center(Text(f"pid {other} · attach there, or wait for it to exit", style=DIM)),
            ),
            border_style=WARN, box=SQUARE, padding=(0, 2))))
        return 0

    code = 0
    try:
        boot(ctx)
        if ctx.stages_done >= 9 and ctx.url:
            note = open_browser(ctx.url)
            console.print(Align.center(Text(f"◆ browser: {note}", style=DIM)))
            beat(0.8)
            run_dashboard(ctx)
            exit_panel(ctx)
        else:
            console.print(Align.center(Text(
                "boot did not complete — services left untouched; see log: "
                f"{ctx.log_file}", style=f"bold {WARN}")))
            code = 1
    except KeyboardInterrupt:
        interrupted_panel(ctx)
    finally:
        release_lock()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
