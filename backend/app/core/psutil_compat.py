"""Pure-Python /proc-based psutil fallback for Termux/Android where psutil cannot build.

Implements only the minimal API used by m-agent (memory, CPU, child process listing,
terminate/kill). No C extension, no third-party dependency. Used only when psutil is absent.
"""
from __future__ import annotations
import os, signal, time
from collections import namedtuple

NoSuchProcess = type("NoSuchProcess", (Exception,), {})
AccessDenied = type("AccessDenied", (Exception,), {})
PermissionDenied = AccessDenied

_svmem = namedtuple("svmem", ["total", "available", "percent", "used", "free"])
_cpu_last: tuple[int, int] | None = None


def get_psutil():
    try:
        import psutil  # type: ignore
        return psutil
    except Exception:
        return __import__("app.core.psutil_compat", fromlist=["self"])


def virtual_memory():
    info = {}
    try:
        with open("/proc/meminfo", "r") as f:
            for line in f:
                k, _, rest = line.partition(":")
                parts = rest.strip().split()
                if parts:
                    info[k] = int(parts[0]) * 1024
    except OSError:
        return _svmem(0, 0, 0.0, 0, 0)
    total = info.get("MemTotal", 0)
    available = info.get("MemAvailable", info.get("MemFree", 0) + info.get("Cached", 0) + info.get("Buffers", 0))
    used = max(total - available, 0)
    percent = round(100.0 * used / total, 1) if total else 0.0
    return _svmem(total, available, percent, used, info.get("MemFree", 0))


def cpu_count() -> int:
    return os.cpu_count() or 1


def cpu_percent(interval: float = 0.0) -> float:
    global _cpu_last
    if interval:
        time.sleep(interval)
    try:
        with open("/proc/stat", "r") as f:
            parts = list(map(int, f.readline().split()[1:]))
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        prev = _cpu_last
        _cpu_last = (total, idle)
        if prev and total > prev[0]:
            return round(100.0 * (1.0 - (idle - prev[1]) / (total - prev[0])), 1)
    except OSError:
        pass
    return 0.0


def _proc_stat(pid: int) -> list[str] | None:
    try:
        with open(f"/proc/{pid}/stat", "r") as f:
            data = f.read()
        # comm may contain spaces/parentheses; split after last ')'
        return data.rsplit(")", 1)[1].strip().split()
    except OSError:
        return None


class Process:
    def __init__(self, pid: int | None = None):
        self.pid = os.getpid() if pid is None else int(pid)
        if not os.path.isdir(f"/proc/{self.pid}"):
            raise NoSuchProcess(self.pid)

    def name(self) -> str:
        try:
            with open(f"/proc/{self.pid}/status", "r") as f:
                for line in f:
                    if line.startswith("Name:"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
        return "unknown"

    def status(self) -> str:
        try:
            with open(f"/proc/{self.pid}/status", "r") as f:
                for line in f:
                    if line.startswith("State:"):
                        return line.split(":", 1)[1].strip().split()[0]
        except OSError:
            pass
        return "unknown"

    def ppid(self) -> int:
        st = _proc_stat(self.pid)
        return int(st[1]) if st and len(st) > 1 else 0

    def parents(self) -> list["Process"]:
        out = []
        cur = self.ppid()
        seen = {self.pid}
        while cur and cur not in seen and os.path.isdir(f"/proc/{cur}"):
            seen.add(cur)
            out.append(Process(cur))
            cur = out[-1].ppid()
        return out

    def children(self, recursive: bool = True) -> list["Process"]:
        if not os.path.isdir("/proc"):
            return []
        parents: dict[int, int] = {}
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            st = _proc_stat(int(entry))
            if st and len(st) > 1:
                parents[int(entry)] = int(st[1])
        result: list[Process] = []
        frontier = [self.pid]
        seen = {self.pid}
        while frontier:
            cur = frontier.pop()
            for child, par in parents.items():
                if par == cur and child not in seen:
                    seen.add(child)
                    p = Process(child)
                    result.append(p)
                    if recursive:
                        frontier.append(child)
        return result

    def cpu_percent(self, interval: float = 0) -> float:
        return 0.0

    def memory_info(self):
        try:
            with open(f"/proc/{self.pid}/statm", "r") as f:
                rss_pages = int(f.read().split()[1])
            return namedtuple("pmem", ["rss"])(rss_pages * os.sysconf("SC_PAGE_SIZE"))
        except (OSError, ValueError, IndexError):
            return namedtuple("pmem", ["rss"])(0)

    def terminate(self) -> None:
        try:
            os.kill(self.pid, signal.SIGTERM)
        except ProcessLookupError as e:
            raise NoSuchProcess(self.pid) from e
        except PermissionError as e:
            raise AccessDenied(self.pid) from e

    def kill(self) -> None:
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError as e:
            raise NoSuchProcess(self.pid) from e
        except PermissionError as e:
            raise AccessDenied(self.pid) from e


def _svmem(total, available, percent, used, free):
    return namedtuple("svmem", ["total", "available", "percent", "used", "free"])(total, available, percent, used, free)
