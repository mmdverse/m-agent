"""Minimal real HTTP and SOCKS5 proxies for verifying Internet Gateway proxy routing."""
from __future__ import annotations
import asyncio, socket
from urllib.parse import urlparse


async def _relay(a: asyncio.StreamReader, b: asyncio.StreamWriter):
    try:
        while True:
            data = await a.read(65536)
            if not data:
                break
            b.write(data)
            await b.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            b.close()
        except Exception:
            pass


class HTTPProxy:
    def __init__(self):
        self.count = 0
        self.server = None
        self.port = 0

    async def start(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, reader, writer):
        try:
            line = await reader.readline()
            if not line:
                return
            parts = line.decode("latin-1").strip().split()
            if len(parts) < 3:
                return
            method, target, version = parts
            headers = {}
            while True:
                h = await reader.readline()
                if h in (b"\r\n", b""):
                    break
                k, _, v = h.decode("latin-1").partition(":")
                headers[k.strip().lower()] = v.strip()
            self.count += 1
            if method.upper() == "CONNECT":
                host, _, port = target.partition(":")
                up = await asyncio.open_connection(host, int(port or 443))
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                await asyncio.gather(_relay(reader, up[1]), _relay(up[0], writer))
            else:
                u = urlparse(target)
                up = await asyncio.open_connection(u.hostname, u.port or (443 if u.scheme == "https" else 80))
                up[1].write(line)
                for k, v in headers.items():
                    if k not in ("proxy-connection", "proxy-authorization"):
                        up[1].write(f"{k}: {v}\r\n".encode("latin-1"))
                up[1].write(b"\r\n")
                await up[1].drain()
                await asyncio.gather(_relay(reader, up[1]), _relay(up[0], writer))
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass


class SOCKS5Proxy:
    def __init__(self):
        self.count = 0
        self.server = None
        self.port = 0

    async def start(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, reader, writer):
        try:
            greet = await reader.readexactly(3)
            if greet[0] != 5:
                return
            writer.write(b"\x05\x00")
            await writer.drain()
            head = await reader.readexactly(4)
            ver, cmd, rsv, atyp = head
            if atyp == 1:
                host = socket.inet_ntoa(await reader.readexactly(4))
            elif atyp == 3:
                ln = (await reader.readexactly(1))[0]
                host = (await reader.readexactly(ln)).decode()
            elif atyp == 4:
                host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
            else:
                return
            port = int.from_bytes(await reader.readexactly(2), "big")
            self.count += 1
            up = await asyncio.open_connection(host, port)
            bound = socket.inet_aton("127.0.0.1")
            writer.write(b"\x05\x00\x00\x01" + bound + (0).to_bytes(2, "big"))
            await writer.drain()
            await asyncio.gather(_relay(reader, up[1]), _relay(up[0], writer))
        except Exception:
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass
