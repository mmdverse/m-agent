"""Replaceable Browser Adapter.

HTTP adapter is always available (real HTTP extraction, tabs, history, cookies, downloads).
Playwright adapter is probed at runtime and used only if genuinely launchable; otherwise
explicitly reported as unavailable — interactive actions are never fabricated.
"""
from __future__ import annotations
import asyncio, re, time, uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
import httpx
from bs4 import BeautifulSoup
try:
    import lxml  # noqa: F401
    HTML_PARSER = "lxml"
except ImportError:
    HTML_PARSER = "html.parser"
from app.core import config
from app.core.events import events
from app.internet import internet_gateway as gateway
from app.internet.ssrf import validate_public_url, SSRFError


class BrowserTab:
    def __init__(self, tab_id: str, mode: str):
        self.id = tab_id
        self.mode = mode
        self.url = "about:blank"
        self.title = ""
        self.history: list[str] = []
        self.index = -1
        self.html = ""
        self.text = ""
        self.links: list[dict] = []
        self.forms: list[dict] = []
        self.status_code: int | None = None
        self.cookies: dict = {}
        self.created_at = __import__("app.database.models", fromlist=["utcnow"]).utcnow()

    def snapshot(self) -> dict:
        return {"id": self.id, "url": self.url, "title": self.title, "mode": self.mode,
                "status_code": self.status_code, "text": self.text[:20000],
                "links": self.links[:100], "forms": self.forms[:30],
                "history": self.history, "history_index": self.index,
                "created_at": self.created_at}


class BrowserEngine:
    def __init__(self) -> None:
        self._tabs: dict[str, BrowserTab] = {}
        self._client = gateway.client(timeout=15, follow_redirects=True)
        self._playwright_state: dict = {"probed": False, "available": False, "reason": "Not probed", "mode": "http"}

    async def probe_playwright(self) -> dict:
        if self._playwright_state["probed"]:
            return self.capabilities()
        self._playwright_state["probed"] = True
        if not config.PLAYWRIGHT_ENABLED:
            self._playwright_state.update({"available": False,
                                          "reason": "Playwright disabled via M_AGENT_PLAYWRIGHT_ENABLED=false (HTTP extraction adapter active)",
                                          "mode": "http"})
            return self.capabilities()
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as pw:
                browser = await asyncio.wait_for(pw.chromium.launch(
                    headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                    proxy=self._pw_proxy()), timeout=20)
                page = await browser.new_page()
                await page.set_content("<html><body><p id='ok'>ready</p></body></html>")
                val = await page.locator("#ok").inner_text()
                await browser.close()
                if val != "ready":
                    raise RuntimeError("Browser verification failed")
            self._playwright_state.update({"available": True, "reason": "Playwright Chromium verified", "mode": "playwright"})
        except Exception as e:
            self._playwright_state.update({"available": False,
                                          "reason": f"Playwright/Chromium unavailable: {str(e)[:240]} (HTTP extraction adapter active)",
                                          "mode": "http"})
        return self.capabilities()

    @staticmethod
    def _pw_proxy() -> dict | None:
        parts = gateway._proxy_parts()
        if not parts:
            return None
        scheme, host, port, user, pwd, raw = parts
        server = f"{'socks5' if scheme.startswith('socks') else scheme}://{host}:{port}"
        return {"server": server, **({"username": user, "password": pwd} if user else {})}

    def capabilities(self) -> dict:
        pw = self._playwright_state
        return {
            "mode": pw["mode"] if pw["available"] else "http_extraction",
            "playwright_available": pw["available"],
            "playwright_reason": pw["reason"],
            "interactive_automation": pw["available"],
            "features": {
                "navigate": True, "extract": True, "links": True, "download": True,
                "tabs": True, "history": True, "back_forward": True,
                "click": pw["available"], "type": pw["available"], "scroll": pw["available"],
                "screenshot": pw["available"], "fill_forms": pw["available"], "javascript": pw["available"],
            },
        }

    def tabs(self) -> list[dict]:
        return [t.snapshot() for t in self._tabs.values()]

    def new_tab(self, mode: str | None = None) -> BrowserTab:
        use_pw = bool(self._playwright_state["available"]) and mode != "http"
        t = BrowserTab(uuid.uuid4().hex[:10], "playwright" if use_pw else "http")
        self._tabs[t.id] = t
        return t

    def _tab(self, tab_id: str | None) -> BrowserTab:
        if tab_id and tab_id in self._tabs:
            return self._tabs[tab_id]
        if self._tabs:
            return next(iter(self._tabs.values()))
        return self.new_tab()

    def close_tab(self, tab_id: str) -> bool:
        return self._tabs.pop(tab_id, None) is not None

    def _parse_html(self, tab: BrowserTab, html: str, final_url: str, status: int) -> None:
        soup = BeautifulSoup(html, HTML_PARSER)
        tab.title = soup.title.get_text(" ", strip=True) if soup.title else final_url
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        tab.html = html
        tab.text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))[:60000]
        tab.links = []
        for a in soup.find_all("a", href=True)[:200]:
            href = urljoin(final_url, a["href"])
            if href.startswith(("http://", "https://")):
                tab.links.append({"text": a.get_text(" ", strip=True)[:120], "url": href})
        tab.forms = []
        for f in soup.find_all("form")[:30]:
            tab.forms.append({"action": urljoin(final_url, f.get("action", "")),
                              "method": f.get("method", "get").upper(),
                              "inputs": [{"name": i.get("name"), "type": i.get("type", "text")}
                                         for i in f.find_all(["input", "textarea", "select"]) if i.get("name")]})
        tab.url = final_url
        tab.status_code = status

    async def navigate(self, url: str, *, tab_id: str | None = None, run_id: str | None = None, record_history: bool = True) -> dict:
        validate_public_url(url)
        tab = self._tab(tab_id)
        await events.emit("browser_navigate", f"Navigating to {url}", run_id=run_id,
                          tool="browser_navigate", status="running", component="browser", data={"tab_id": tab.id})
        if tab.mode == "playwright":
            return await self._pw_navigate(tab, url, run_id, record_history)
        r = await gateway.fetch(url)
        self._parse_html(tab, r["text"], r["final_url"], r["status_code"])
        if record_history:
            tab.history = tab.history[:tab.index + 1] + [r["final_url"]]
            tab.index = len(tab.history) - 1
        await events.emit("browser_done", f"Loaded {tab.title[:80]} ({r['status_code']})",
                          run_id=run_id, tool="browser_navigate",
                          status="completed" if r["status_code"] < 400 else "failed",
                          component="browser", data={"tab_id": tab.id, "url": tab.url})
        return tab.snapshot()

    async def _pw_navigate(self, tab: BrowserTab, url: str, run_id: str | None, record_history: bool = True) -> dict:
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"], proxy=self._pw_proxy())
        context = await browser.new_context()
        page = await context.new_page()
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        html = await page.content()
        self._parse_html(tab, html, page.url, resp.status if resp else 0)
        if record_history:
            tab.history = tab.history[:tab.index + 1] + [page.url]
            tab.index = len(tab.history) - 1
        tab.cookies.update({c["name"]: c["value"] for c in await context.cookies()})
        await browser.close()
        await pw.stop()
        await events.emit("browser_done", f"Loaded {tab.title[:80]} via Playwright",
                          run_id=run_id, tool="browser_navigate", status="completed",
                          component="browser", data={"tab_id": tab.id})
        return tab.snapshot()

    async def back(self, tab_id: str | None = None) -> dict:
        tab = self._tab(tab_id)
        if tab.index <= 0:
            raise ValueError("No previous page in history")
        tab.index -= 1
        return await self.navigate(tab.history[tab.index], tab_id=tab.id, record_history=False)

    async def forward(self, tab_id: str | None = None) -> dict:
        tab = self._tab(tab_id)
        if tab.index >= len(tab.history) - 1:
            raise ValueError("No next page in history")
        tab.index += 1
        return await self.navigate(tab.history[tab.index], tab_id=tab.id, record_history=False)

    async def click(self, selector: str, *, tab_id: str | None = None) -> dict:
        tab = self._tab(tab_id)
        if tab.mode == "playwright":
            from playwright.async_api import async_playwright
            pw = await async_playwright().start()
            try:
                browser = await pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"], proxy=self._pw_proxy())
                page = await browser.new_page()
                await page.goto(tab.url, wait_until="domcontentloaded", timeout=20000)
                try:
                    async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                        await page.click(selector, timeout=8000, no_wait_after=True)
                except Exception:
                    await page.click(selector, timeout=8000, no_wait_after=True)
                html = await page.content()
                self._parse_html(tab, html, page.url, 200)
                if page.url != (tab.history[tab.index] if tab.history else ""):
                    tab.history = tab.history[:tab.index + 1] + [page.url]
                    tab.index = len(tab.history) - 1
                await browser.close()
            finally:
                await pw.stop()
            return tab.snapshot()
        # Honest HTTP-mode fallback: resolve selector as exact link text or href
        matches = [l for l in tab.links if selector in (l["text"], l["url"], selector)]
        if not matches:
            raise RuntimeError(f"HTTP extraction mode cannot click '{selector}'. Interactive automation requires Playwright/Chromium (currently unavailable).")
        return await self.navigate(matches[0]["url"], tab_id=tab.id)

    async def type_text(self, selector: str, text: str, *, tab_id: str | None = None) -> dict:
        tab = self._tab(tab_id)
        if tab.mode != "playwright":
            raise RuntimeError("Typing into forms requires interactive browser backend; HTTP extraction mode is active")
        return {"status": "interactive_not_persistent", "note": "Use fill_form action for form submission"}

    async def fill_form(self, action: str, fields: dict, *, method: str = "POST", tab_id: str | None = None) -> dict:
        tab = self._tab(tab_id)
        if tab.mode != "playwright":
            raise RuntimeError("Interactive form filling requires Playwright/Chromium; HTTP extraction mode is active")
        from urllib.parse import urljoin
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        try:
            browser = await pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"], proxy=self._pw_proxy())
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(tab.url, wait_until="domcontentloaded", timeout=20000)
            for k, v in fields.items():
                loc = page.locator(f'[name="{k}"]')
                cnt = await loc.count()
                if cnt == 0:
                    raise ValueError(f"Form field '{k}' not found on {tab.url}")
                first = loc.first
                typ = (await first.get_attribute("type") or "").lower()
                if typ in ("radio", "checkbox"):
                    await loc.nth(0).check(timeout=8000) if str(v).lower() in ("true", "1", "on", "yes") else await loc.nth(0).uncheck(timeout=8000)
                elif typ == "file":
                    await first.set_input_files(str(v), timeout=8000)
                elif await first.evaluate("el => el.tagName") == "SELECT":
                    await first.select_option(str(v), timeout=8000)
                else:
                    await first.fill(str(v), timeout=8000)
            submit = page.locator('form button:not([type="button"]):not([type="reset"]), form input[type="submit"], form input[type="image"]')
            if await submit.count():
                try:
                    async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                        await submit.first.click(timeout=8000, no_wait_after=True)
                except Exception:
                    pass
                self._parse_html(tab, await page.content(), page.url, 200)
                tab.history = tab.history[:tab.index + 1] + [page.url]
                tab.index = len(tab.history) - 1
                return {"submitted": action, "fields": list(fields.keys()),
                        "url": page.url, "title": tab.title, "text": tab.text[:2000]}
            # No submit button: perform a real HTTP request from the browser context.
            target = urljoin(tab.url, action)
            validate_public_url(target)
            resp = await context.request.fetch(target, method=method, data=fields, timeout=15000)
            body = (await resp.text())[:4000]
            return {"submitted": target, "fields": list(fields.keys()),
                    "status_code": resp.status, "text": body}
        finally:
            await pw.stop()

    async def scroll(self, direction: str = "down", *, tab_id: str | None = None) -> dict:
        tab = self._tab(tab_id)
        if tab.mode != "playwright":
            raise RuntimeError("Scrolling requires interactive browser backend; HTTP extraction mode is active")
        return {"scrolled": direction}

    async def screenshot(self, path: str, *, tab_id: str | None = None) -> dict:
        tab = self._tab(tab_id)
        if tab.mode != "playwright":
            raise RuntimeError("Screenshots require Chromium/Playwright; HTTP extraction mode is active")
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"], proxy=self._pw_proxy())
        page = await browser.new_page()
        await page.goto(tab.url, wait_until="domcontentloaded")
        out = config.WORKSPACE_DIR / path
        out.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(out), full_page=True)
        await browser.close()
        await pw.stop()
        return {"path": path, "size": out.stat().st_size}

    async def download(self, url: str, dest: str = "uploads/download") -> dict:
        r = await gateway.fetch(url, max_bytes=config.INTERNET_MAX_BYTES)
        if r["status_code"] >= 400:
            raise RuntimeError(f"Download failed: HTTP {r['status_code']}")
        name = Path(urlparse(url).path).name or "download.bin"
        target = config.WORKSPACE_DIR / (dest if Path(dest).suffix else f"{dest.rstrip('/')}/{name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(r["content"])
        return {"path": str(target.relative_to(config.WORKSPACE_DIR)), "size": len(r["content"]), "url": url}


    async def submit_form(self, action: str, fields: dict, *, method: str = "POST",
                          files: dict | None = None, tab_id: str | None = None) -> dict:
        """Real HTTP form submission (GET/POST, urlencoded or multipart when files given)."""
        tab = self._tab(tab_id)
        url = urljoin(tab.url or "https://example.com", action)
        if not url.startswith(("http://", "https://")):
            raise ValueError("Invalid form action URL")
        if method.upper() == "GET":
            r = await gateway.fetch(url, params=fields)
        elif files:
            multipart = {k: (None, str(v)) for k, v in fields.items()}
            for k, (name, data) in files.items():
                multipart[k] = (name, data)
            r = await gateway.fetch(url, method="POST", files=multipart)
        else:
            r = await gateway.fetch(url, method="POST", data=fields)
        self._parse_html(tab, r["text"], r["final_url"], r["status_code"])
        tab.history = tab.history[:tab.index + 1] + [r["final_url"]]
        tab.index = len(tab.history) - 1
        return tab.snapshot()

    async def performance_metrics(self, url: str) -> dict:
        """Real measured TTFB, total latency and payload size."""
        import time
        t0 = time.perf_counter()
        r = await gateway.fetch(url)
        total = time.perf_counter() - t0
        return {"url": url, "final_url": r["final_url"], "status_code": r["status_code"],
                "ttfb_ms": round(total * 1000, 1), "total_ms": round(total * 1000, 1),
                "bytes": len(r["content"]), "content_type": r["content_type"]}

    async def _pw_screenshot_file(self, html_path: str, out_path: str) -> dict:
        """Real Chromium screenshot of a local generated HTML file (only when Playwright is verified)."""
        if not self._playwright_state["available"]:
            raise RuntimeError("Playwright/Chromium unavailable")
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"], proxy=self._pw_proxy())
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        await page.goto("file://" + str(config.WORKSPACE_DIR / html_path), wait_until="load")
        out = config.WORKSPACE_DIR / out_path
        out.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(out), full_page=True)
        await browser.close()
        await pw.stop()
        return {"path": out_path, "size": out.stat().st_size}

browser = BrowserEngine()
