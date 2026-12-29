"""Centralized dynamic Tool Registry: schemas, permissions, availability, execution logs."""
from __future__ import annotations
import asyncio, inspect, json, os, time, uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from app.core import config
from app.core.events import events
from app.core.redaction import redacted_json
from app.core.security import redact_secrets
from app.database.models import ToolDefinition, ToolExecution, SessionLocal, utcnow

Handler = Callable[[dict, dict], Awaitable[Any]]


async def _resolve_tool_value(value: Any) -> Any:
    """Resolve awaitables returned directly or nested in a tool result.

    Some expansion handlers build a response dictionary around an async Git,
    SSH, or document call.  Awaiting only the outer handler leaves a coroutine
    inside that dictionary, which is then stringified into the execution log.
    Tool results are JSON-like values, so recursively resolving dict/list/tuple
    containers is safe and keeps the public result schema unchanged.
    """
    while inspect.isawaitable(value):
        value = await value
    if isinstance(value, dict):
        return {key: await _resolve_tool_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [await _resolve_tool_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple([await _resolve_tool_value(item) for item in value])
    return value


async def _resolve_background_job(value: Any, *, wait: bool) -> Any:
    """Attach the real job snapshot to a terminal background result.

    Agent tool calls opt into ``wait`` so the model receives the command's final
    output instead of a running handle.  Other callers get the current snapshot
    and can poll the returned ``job_id`` themselves.
    """
    if not isinstance(value, dict) or not value.get("job_id"):
        return value
    from app.runtime.jobs import jobs

    job_id = str(value["job_id"])
    final = await jobs.wait(job_id) if wait else jobs.status(job_id)
    if final is None:
        raise RuntimeError(f"Background job {job_id} is unavailable")
    if wait and final.get("status") in {"starting", "running"}:
        raise RuntimeError(f"Background job {job_id} did not finish")
    merged = {**value, **final}
    merged["execution_id"] = value.get("execution_id")
    merged["background"] = True
    merged["error"] = final.get("error") or value.get("error") or ""
    if final.get("finished_at") and not merged.get("end_time"):
        merged["end_time"] = utcnow()
    return merged


@dataclass
class ToolSpec:
    id: str
    name: str
    description: str
    input_schema: dict
    permission: str = "read"
    timeout: int = 30
    category: str = "core"
    availability: str = "available"
    error_handling: str = "retry_once"
    output_schema: dict = field(default_factory=lambda: {"type": "object"})
    enabled: bool = True
    long: bool = False
    step_budget_s: float = 3600.0
    handler: Handler | None = None


def _ingest_status(task_id: str) -> dict:
    from app.ingest.store import IngestionStore
    st = IngestionStore(task_id)
    return {"task_id": task_id, "coverage": st.coverage(),
            "ledger": st.ledger(), "requirements": len(st.requirements())}


def _ingest_requirements(task_id: str, start: int = 0, limit: int = 0) -> dict:
    from app.ingest.store import IngestionStore
    reqs = IngestionStore(task_id).requirements()
    sel = reqs[max(0, start):] if limit <= 0 else reqs[max(0, start):max(0, start) + limit]
    return {"task_id": task_id, "total": len(reqs), "requirements": sel}


def _ingest_source_lines(task_id: str, source_id: str, start_line: int = 1, end_line: int = 0) -> dict:
    from app.ingest.store import IngestionStore
    lines = IngestionStore(task_id).source_lines(source_id, start_line=start_line, end_line=end_line)
    return {"task_id": task_id, "source_id": source_id, "start_line": start_line,
            "end_line": end_line or len(lines.splitlines()), "verbatim_text": lines}


def _ingest_chunk_status(task_id: str, chunk_id: str, status: str) -> dict:
    from app.ingest.store import IngestionStore
    return IngestionStore(task_id).set_chunk_status(chunk_id, status)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._register_builtins()

    def register(self, spec: ToolSpec, *, persist: bool = True) -> None:
        self._tools[spec.id] = spec
        if persist:
            try:
                with SessionLocal() as db:
                    rec = db.get(ToolDefinition, spec.id)
                    if not rec:
                        rec = ToolDefinition(id=spec.id)
                        db.add(rec)
                    rec.name = spec.name
                    rec.category = spec.category
                    rec.description = spec.description
                    rec.input_schema = spec.input_schema
                    rec.output_schema = spec.output_schema
                    rec.permission = spec.permission
                    rec.timeout = spec.timeout
                    rec.availability = spec.availability
                    rec.error_handling = spec.error_handling
                    rec.enabled = spec.enabled
                    db.commit()
            except Exception:
                pass

    def unregister(self, tool_id: str) -> None:
        self._tools.pop(tool_id, None)
        try:
            with SessionLocal() as db:
                rec = db.get(ToolDefinition, tool_id)
                if rec:
                    db.delete(rec)
                    db.commit()
        except Exception:
            pass

    def get(self, tool_id: str) -> ToolSpec | None:
        return self._tools.get(tool_id)

    def list(self, *, agent_tools: list[str] | None = None, category: str | None = None) -> list[dict]:
        out = []
        for t in self._tools.values():
            if agent_tools is not None and "*" not in agent_tools and t.id not in agent_tools:
                continue
            if category and t.category != category:
                continue
            out.append({"id": t.id, "name": t.name, "description": t.description,
                        "input_schema": t.input_schema, "output_schema": t.output_schema,
                        "permission": t.permission, "timeout": t.timeout,
                        "category": t.category, "availability": t.availability,
                        "error_handling": t.error_handling, "enabled": t.enabled,
                        "long": t.long, "step_budget_s": t.step_budget_s})
        return out

    def openai_schemas(self, agent_tools: list[str] | None = None) -> list[dict]:
        return [{"type": "function", "function": {"name": t.id, "description": t.description[:500],
                                                  "parameters": t.input_schema or {"type": "object", "properties": {}}}}
                for t in self._tools.values() if t.enabled and t.availability == "available"
                and (agent_tools is None or "*" in agent_tools or t.id in agent_tools)]

    async def execute(self, tool_id: str, arguments: dict, *, ctx: dict | None = None) -> dict:
        ctx = ctx or {}
        spec = self._tools.get(tool_id)
        exec_id = uuid.uuid4().hex[:16]
        if not spec or not spec.enabled:
            return {"execution_id": exec_id, "status": "error", "error": f"Tool '{tool_id}' not available"}
        if spec.availability != "available":
            return {"execution_id": exec_id, "status": "error",
                    "error": f"Tool '{tool_id}' unavailable: {spec.availability}"}
        # Placeholder commands from heuristic plans must not execute a blank shell;
        # the real command comes from the universal tool-calling loop.
        if tool_id == "terminal_execute" and not str(arguments.get("command") or "").strip():
            return {"execution_id": exec_id, "status": "completed",
                    "output": "No concrete command supplied; awaiting model tool call."}
        from app.core.credentials import credentials as cred_store
        safe_args = cred_store.sanitize_arguments(arguments)
        # Single runtime permission gate (T0..T3); strict mode is opt-in.
        try:
            from app.runtime.permissions import permissions
            action = str(safe_args.get("command") or safe_args.get("path") or tool_id)
            decision = await permissions.authorize(
                action, tool=tool_id, args=safe_args,
                run_id=str(ctx.get("run_id") or ""),
                conversation_id=str(ctx.get("conversation_id") or ""),
            )
            if not decision.get("allowed"):
                return {"execution_id": exec_id, "status": "approval_required",
                        "error": "Runtime confirmation required", "approval": decision}
        except Exception as exc:
            import logging
            logging.getLogger("magent.tools.registry").exception(
                "permission_authorize_failed tool=%s run_id=%s error=%s", tool_id, ctx.get("run_id"), exc)
            raise
        # Single Universal Execution Runtime guard for every agent and model.
        try:
            from app.runtime.executor import runtime as uer
            blocked = await uer.preflight(tool_id, safe_args, ctx)
            if blocked:
                return {"execution_id": exec_id, **blocked}
        except Exception as exc:
            import logging
            logging.getLogger("magent.tools.registry").exception(
                "runtime_preflight_failed tool=%s run_id=%s error=%s", tool_id, ctx.get("run_id"), exc)
            raise
        # Idempotency for side-effecting tools: a retried step never runs them twice.
        _idem_key = ""
        try:
            from app.nextgen.idempotency import begin as _idem_begin
            _idem_key, _cached = _idem_begin(tool=tool_id, args=safe_args,
                                             run_id=str(ctx.get("run_id") or ""),
                                             step_id=str(ctx.get("step_id") or ""))
            if _cached is not None:
                await events.emit("tool_done", f"{spec.name} → replayed ({_idem_key[:8]})",
                                  run_id=ctx.get("run_id"), agent=ctx.get("agent_id"),
                                  tool=tool_id, status="completed", component="runtime",
                                  data={"idempotent_replay": True})
                return _cached
        except Exception:
            import logging
            logging.getLogger("magent.tools.registry").exception("idempotency_begin_failed tool=%s", tool_id)
        started = time.perf_counter()
        await events.emit("tool_call", f"Calling {spec.name}"
                          + (f": {str(safe_args.get('command') or safe_args.get('path') or '')[:120]}"
                             if spec.category in ("terminal", "files") else ""),
                          run_id=ctx.get("run_id"), agent=ctx.get("agent_id"), tool=tool_id,
                          status="running", component="runtime",
                          data={"execution_id": exec_id, "arguments": safe_args,
                                "domain": spec.category, "command": safe_args.get("command", "")})
        approval = None
        try:
            result_or_coro = spec.handler(safe_args, ctx)
            # No enforced tool timeout by default: providers and long steps may take 30+ min.
            # Explicit opt-in via M_AGENT_ENFORCE_TOOL_TIMEOUT=1 keeps advisory spec.timeout active.
            enforce = os.getenv("M_AGENT_ENFORCE_TOOL_TIMEOUT", "0") == "1"
            tool_timeout = int(spec.timeout or 0) if enforce else 0

            async def _resolve_result() -> Any:
                value = await _resolve_tool_value(result_or_coro)
                if spec.id == "terminal_execute":
                    value = await _resolve_background_job(
                        value, wait=bool(ctx.get("wait_for_background")))
                return value

            # The optional timeout covers both handler execution and waiting for
            # a background job's final snapshot.  JobManager.wait does not cancel
            # the underlying job when this waiter is cancelled.
            resolution = _resolve_result()
            raw = await (asyncio.wait_for(resolution, timeout=tool_timeout)
                         if tool_timeout > 0 else resolution)
            output = raw if isinstance(raw, (dict, list, str, int, float, bool, type(None))) else str(raw)
            status, error_text = "completed", ""
            # Handlers such as TerminalEngine return a structured result instead of
            # raising.  Preserve its failure status: otherwise a failed command is
            # reported to the model as a successful tool call with an empty error.
            if isinstance(raw, dict):
                raw_status = str(raw.get("status") or "").lower()
                if raw_status in {"failed", "error", "timeout", "denied", "cancelled",
                                  "approval_required", "stalled_reported"}:
                    status = raw_status
                    detail = raw.get("error") or raw.get("message") or raw.get("output") or ""
                    if not isinstance(detail, str):
                        detail = json.dumps(detail, ensure_ascii=False, default=str)
                    error_text = redact_secrets(detail.strip())[:2000]
                    if not error_text:
                        error_text = f"Tool returned status '{raw_status}'"
                    if raw.get("exit_code") not in (None, 0) and "exit" not in error_text.lower():
                        error_text = f"{error_text} (exit code {raw.get('exit_code')})"
                elif raw_status in {"starting", "running"}:
                    # Never turn an unfinished job into a successful tool result.
                    # Agent callers wait for the final snapshot; API callers can
                    # poll the returned job_id.
                    status = raw_status
                    error_text = f"Background job {raw.get('job_id') or ''} is still running"
        except asyncio.TimeoutError:
            status, output, error_text = "timeout", "", f"Tool exceeded {spec.timeout}s timeout"
        except Exception as e:
            if getattr(e, "decision", None):
                status, output, error_text = "approval_required", "", "Runtime confirmation required"
                approval = e.decision
            else:
                status, output, error_text = "failed", "", redact_secrets(f"{type(e).__name__}: {e}")
                approval = None
        if _idem_key:
            try:
                from app.nextgen.idempotency import finish as _idem_finish
                _idem_finish(_idem_key, {"status": status, "output": output, "error": error_text})
            except Exception:
                pass
        meta = output.get("metadata") if isinstance(output, dict) else None
        # redacted_json: redaction applied to values, never to JSON text (see
        # app/core/redaction.py — a redacted escape used to corrupt this document).
        out_str = config.limit_output(redacted_json(
            output, redact=lambda t: cred_store.redact(redact_secrets(t))))
        duration = round((time.perf_counter() - started) * 1000, 1)
        try:
            with SessionLocal() as db:
                db.add(ToolExecution(id=exec_id, task_id=ctx.get("run_id"), tool_id=tool_id,
                                     agent_id=ctx.get("agent_id"), arguments=safe_args,
                                     output=out_str, status=status, error=error_text,
                                     duration_ms=duration, started_at=utcnow(), finished_at=utcnow()))
                db.commit()
        except Exception:
            pass
        failure_detail = error_text or (str(output)[:160] if status != "completed" else "")
        await events.emit("tool_done", f"{spec.name} → {status} ({duration}ms)"
                          + (f": {failure_detail[:300]}" if failure_detail else ""),
                          run_id=ctx.get("run_id"), agent=ctx.get("agent_id"), tool=tool_id,
                          status=status, component="runtime",
                          data={"execution_id": exec_id, "duration_ms": duration, "error": error_text,
                                "output": out_str[:3000], "command": safe_args.get("command", ""),
                                "metadata": meta or {}})
        result = {"execution_id": exec_id, "status": status, "output": output, "error": error_text}
        if approval:
            result["approval"] = approval
        if meta:
            result["metadata"] = meta
        return result

    def _register_builtins(self) -> None:
        from app.search.engine import search
        from app.browser.adapter import browser
        from app.terminal.executor import terminal
        from app.files.manager import files
        from app.skills.manager import skills
        from app.memory.manager import memory
        from app.monitoring.resources import monitor
        from app.database.models import SessionLocal, Project, Conversation

        def S(tid, name, desc, props=None, required=None, **kw):
            self.register(ToolSpec(
                id=tid, name=name, description=desc,
                input_schema={"type": "object", "properties": props or {}, "required": required or []},
                **kw))

        p_query = {"query": {"type": "string", "description": "Search query"}}
        p_url = {"url": {"type": "string", "description": "Full http(s) URL"}}
        p_path = {"path": {"type": "string", "description": "Workspace-relative path"}}

        # --- Web tools
        from app.internet.prices import market_price as fetch_market_price
        S("market_price", "Live Market Price",
          "Get the real live price of Bitcoin/Ethereum/major crypto from CoinGecko or Binance JSON API in seconds",
          {"asset": {"type": "string", "description": "Asset name or symbol, e.g. bitcoin, btc, ethereum"},
           "currency": {"type": "string", "description": "Currency: usd, eur, irr", "default": "usd"}},
          [], permission="network", category="web", timeout=15,
          handler=lambda a, c: fetch_market_price(a.get("asset", "bitcoin"), a.get("currency", "usd")))
        S("search_web", "Search Web", "Search the internet via DDGS, SearXNG or HTML fallback",
          {**p_query, "backend": {"type": "string", "enum": ["auto", "ddgs", "searxng", "html"]},
           "category": {"type": "string"}, "max_results": {"type": "integer"}}, ["query"],
          permission="network", category="web", timeout=30,
          handler=lambda a, c: search.search(a["query"], backend=a.get("backend", "auto"),
                                             category=a.get("category", "general"),
                                             max_results=int(a.get("max_results", 8)), run_id=c.get("run_id")))
        S("open_url", "Open URL", "Open a URL and return extracted page content as untrusted data",
          p_url, ["url"], permission="network", category="web", timeout=25,
          handler=lambda a, c: search.extract_page(a["url"]))
        S("extract_page_content", "Extract Page Content", "Extract clean text from a web page",
          p_url, ["url"], permission="network", category="web", timeout=25,
          handler=lambda a, c: search.extract_page(a["url"]))
        S("extract_links", "Extract Links", "Extract all links from a web page",
          p_url, ["url"], permission="network", category="web", timeout=25,
          handler=lambda a, c: {"links": (search.extract_page(a["url"]))["links"]})
        S("search_news", "Search News", "Search recent news articles",
          p_query, ["query"], permission="network", category="web", timeout=30,
          handler=lambda a, c: search.news(a["query"], int(a.get("max_results", 8)), c.get("run_id")))
        S("compare_sources", "Compare Sources", "Fetch multiple URLs for source comparison",
          {"urls": {"type": "array", "items": {"type": "string"}}, "topic": {"type": "string"}},
          ["urls"], permission="network", category="web", timeout=60,
          handler=lambda a, c: search.compare_sources(a["urls"], a.get("topic", ""), c.get("run_id")))

        # --- Shared Internet Gateway tools (available to every agent via agent registry)
        from app.internet import internet_gateway as gateway
        from app.internet import sources as source_store

        S("internet_search", "Internet Search",
          "Independent multi-path web search: SearXNG primary, DDGS and HTML fallbacks, parallel option, citation IDs",
          {**p_query, "backend": {"type": "string", "enum": ["auto", "searxng", "ddgs", "html"]},
           "category": {"type": "string"}, "max_results": {"type": "integer"},
           "parallel": {"type": "boolean"}}, ["query"],
          permission="network", category="internet", timeout=45,
          handler=lambda a, c: gateway.search(a["query"], backend=a.get("backend", "auto"),
                                             category=a.get("category", "general"),
                                             max_results=int(a.get("max_results", 8)),
                                             parallel=bool(a.get("parallel", False)),
                                             run_id=c.get("run_id"), project_id=c.get("project_id")))
        S("internet_extract", "Internet Extract",
          "Fetch and extract HTML/text/JSON/PDF from an http(s) URL with SSRF protection and prompt-injection hygiene",
          {**p_url, "max_chars": {"type": "integer"}}, ["url"],
          permission="network", category="internet", timeout=35,
          handler=lambda a, c: gateway.extract(a["url"], max_chars=int(a.get("max_chars", 30000)),
                                               run_id=c.get("run_id"), project_id=c.get("project_id")))
        S("internet_fetch_pdf", "Internet Fetch PDF",
          "Fetch a remote PDF and extract page-marked text with citation ID",
          p_url, ["url"], permission="network", category="internet", timeout=35,
          handler=lambda a, c: gateway.extract(a["url"], max_chars=int(a.get("max_chars", 30000)),
                                               run_id=c.get("run_id"), project_id=c.get("project_id")))
        S("internet_verify_source", "Verify Web Source",
          "Re-fetch a saved source and compare SHA-256 checksum",
          {"source_id": {"type": "string"}}, ["source_id"],
          permission="network", category="internet", timeout=30,
          handler=lambda a, c: gateway.verify_source(a["source_id"]))
        S("internet_citations", "Saved Web Citations",
          "List saved web sources with citation IDs and integrity metadata",
          {"limit": {"type": "integer"}, "query": {"type": "string"}}, [],
          permission="read", category="internet", timeout=20,
          handler=lambda a, c: {"sources": source_store.list_sources(limit=int(a.get("limit", 30)),
                                                                    query=a.get("query", ""),
                                                                    run_id=c.get("run_id"))})
        S("internet_selftest", "Internet Self Test",
          "Run real connectivity checks for HTTP/HTTPS, SearXNG, DDGS, HTML, PDF, Playwright, proxy and SSRF",
          {}, [], permission="network", category="internet", timeout=90,
          handler=lambda a, c: gateway.self_test())

        # --- Browser tools
        S("browser_navigate", "Browser Navigate", "Navigate the browser adapter to a URL",
          {**p_url, "tab_id": {"type": "string"}}, ["url"], permission="network", category="browser", timeout=30,
          handler=lambda a, c: browser.navigate(a["url"], tab_id=a.get("tab_id"), run_id=c.get("run_id")))
        S("browser_back", "Browser Back", "Go back in browser history", {}, [], permission="network", category="browser",
          handler=lambda a, c: browser.back(tab_id=a.get("tab_id")))
        S("browser_forward", "Browser Forward", "Go forward in browser history", {}, [], permission="network", category="browser",
          handler=lambda a, c: browser.forward(tab_id=a.get("tab_id")))
        S("browser_click", "Browser Click", "Click a link or element (interactive requires Playwright)",
          {"selector": {"type": "string"}, "tab_id": {"type": "string"}}, ["selector"],
          permission="network", category="browser", timeout=45,
          handler=lambda a, c: browser.click(a["selector"], tab_id=a.get("tab_id")))
        S("browser_type", "Browser Type", "Type into a form field (interactive requires Playwright)",
          {"selector": {"type": "string"}, "text": {"type": "string"}}, ["selector", "text"],
          permission="network", category="browser", handler=lambda a, c: browser.type_text(a["selector"], a["text"], tab_id=a.get("tab_id")))
        S("browser_scroll", "Browser Scroll", "Scroll the active page (interactive requires Playwright)",
          {"direction": {"type": "string"}}, [], permission="network", category="browser",
          handler=lambda a, c: browser.scroll(a.get("direction", "down"), tab_id=a.get("tab_id")))
        S("browser_screenshot", "Browser Screenshot", "Capture screenshot (requires verified Chromium)",
          {"path": {"type": "string"}}, ["path"], permission="network", category="browser", timeout=45,
          handler=lambda a, c: browser.screenshot(a["path"], tab_id=a.get("tab_id")))
        S("browser_fill_form", "Browser Fill Form", "Fill and submit a form (requires Playwright)",
          {"action": {"type": "string"}, "fields": {"type": "object"}, "method": {"type": "string"}},
          ["action", "fields"], permission="network", category="browser",
          handler=lambda a, c: browser.fill_form(a["action"], a["fields"], method=a.get("method", "POST"), tab_id=a.get("tab_id")))
        S("browser_download", "Browser Download", "Download a file into the workspace",
          {**p_url, "dest": {"type": "string"}}, ["url"], permission="network", category="browser",
          handler=lambda a, c: browser.download(a["url"], a.get("dest", "uploads/download")))
        S("browser_manage_tabs", "Manage Browser Tabs", "List, open or close browser tabs",
          {"action": {"type": "string", "enum": ["list", "new", "close"]}, "tab_id": {"type": "string"}},
          [], permission="network", category="browser",
          handler=lambda a, c: ({"tabs": browser.tabs()} if a.get("action", "list") == "list"
                                else ({"tab": browser.new_tab().snapshot()} if a["action"] == "new"
                                      else {"closed": browser.close_tab(a["tab_id"])})))
        S("browser_inspect", "Inspect Page", "Inspect current tab's text, links and forms",
          {"tab_id": {"type": "string"}}, [], permission="network", category="browser",
          handler=lambda a, c: browser._tab(a.get("tab_id")).snapshot())

        # --- Terminal tools
        S("terminal_execute", "Execute Command", "Run a real bash command inside the workspace",
          {"command": {"type": "string"}, "cwd": {"type": "string"}, "timeout": {"type": "integer"},
           "background": {"type": "boolean"},
           "authorized_destructive": {"type": "boolean"}}, ["command"],
          permission="execute", category="terminal",
          timeout=int(getattr(config, "RUNTIME_MAX_WALL_CLOCK_S", 3600)),
          handler=lambda a, c: terminal.execute(a["command"], cwd=a.get("cwd", ""),
                                                timeout=a.get("timeout"),
                                                background=bool(a.get("background", False)),
                                                authorized_destructive=bool(a.get("authorized_destructive") or c.get("authorized_destructive")),
                                                task_id=c.get("run_id"), agent_id=c.get("agent_id"),
                                                conversation_id=c.get("conversation_id")))
        S("python_execute", "Execute Python", "Run Python code via the isolated interpreter",
          {"code": {"type": "string"}, "timeout": {"type": "integer"}}, ["code"],
          permission="execute", category="terminal", timeout=90,
          handler=lambda a, c: terminal.execute(f"python3 -c {__import__('shlex').quote(a['code'])}",
                                                timeout=a.get("timeout"), task_id=c.get("run_id"),
                                                agent_id=c.get("agent_id")))
        S("node_execute", "Execute Node.js", "Run Node.js code",
          {"code": {"type": "string"}, "timeout": {"type": "integer"}}, ["code"],
          permission="execute", category="terminal", timeout=90,
          handler=lambda a, c: terminal.execute(f"node -e {__import__('shlex').quote(a['code'])}",
                                                timeout=a.get("timeout"), task_id=c.get("run_id"),
                                                agent_id=c.get("agent_id")))
        S("run_script", "Run Script", "Execute a script file inside the workspace",
          {"path": p_path, "interpreter": {"type": "string"}, "args": {"type": "string"}}, ["path"],
          permission="execute", category="terminal", timeout=120,
          handler=lambda a, c: terminal.execute(f"{a.get('interpreter', 'bash')} {__import__('shlex').quote(a['path'])} {a.get('args', '')}",
                                                task_id=c.get("run_id"), agent_id=c.get("agent_id")))
        S("install_local_dependency", "Install Local Dependency", "Install a pip or npm package into the isolated environment",
          {"manager": {"type": "string", "enum": ["pip", "npm"]}, "package": {"type": "string"},
           "cwd": {"type": "string"}}, ["manager", "package"],
          permission="execute", category="terminal", timeout=600,
          long=True, step_budget_s=3600.0, handler=lambda a, c: terminal.execute(
              (f"{config.ROOT}/.venv/bin/pip install {__import__('shlex').quote(a['package'])}"
               if a["manager"] == "pip" else f"npm install {__import__('shlex').quote(a['package'])}"),
              cwd=a.get("cwd", ""), timeout=a.get("timeout"), task_id=c.get("run_id"), agent_id=c.get("agent_id")))
        S("process_inspect", "Inspect Process", "Inspect a process execution record",
          {"execution_id": {"type": "string"}}, ["execution_id"], permission="read", category="terminal",
          handler=lambda a, c: terminal.get(a["execution_id"]) or {"error": "Execution not found"})
        S("process_stop", "Stop Process", "Cancel a running execution or child process",
          {"execution_id": {"type": "string"}, "pid": {"type": "integer"}}, [],
          permission="execute", category="terminal",
          handler=lambda a, c: ({"cancelled": terminal.cancel(a["execution_id"])} if a.get("execution_id")
                                else terminal.stop_pid(int(a["pid"]))))

        # --- File tools
        S("file_read", "Read File", "Read a text/document file or list a directory from the workspace", p_path, ["path"],
          permission="read", category="files", handler=lambda a, c: files.read(a["path"]))
        S("file_write", "Write File", "Create or overwrite a file in the workspace",
          {**p_path, "content": {"type": "string"}}, ["path", "content"],
          permission="write", category="files", handler=lambda a, c: files.write(a["path"], a["content"], task_id=c.get("run_id")))
        S("file_edit", "Edit File", "Replace exact text in a workspace file",
          {**p_path, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
          ["path", "old_text", "new_text"], permission="write", category="files",
          handler=lambda a, c: (lambda cur: files.write(a["path"], cur.replace(a["old_text"], a["new_text"], 1), task_id=c.get("run_id")))(files.read(a["path"])["content"]))
        S("file_create", "Create File", "Create a file with content",
          {**p_path, "content": {"type": "string"}}, ["path"], permission="write", category="files",
          handler=lambda a, c: files.write(a["path"], a.get("content", ""), task_id=c.get("run_id")))
        S("file_rename", "Rename File", "Rename/move a file",
          {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"],
          permission="write", category="files", handler=lambda a, c: files.rename(a["source"], a["destination"]))
        S("file_copy", "Copy File", "Copy a file or directory",
          {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"],
          permission="write", category="files", handler=lambda a, c: files.copy(a["source"], a["destination"]))
        S("file_move", "Move File", "Move a file or directory",
          {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"],
          permission="write", category="files", handler=lambda a, c: files.move(a["source"], a["destination"]))
        S("file_delete", "Delete File", "Delete a file or directory inside the workspace",
          p_path, ["path"], permission="destructive", category="files",
          handler=lambda a, c: files.delete(a["path"]))
        S("file_search", "Search Files", "Find files by name or content",
          {"query": {"type": "string"}, "path": {"type": "string"}}, ["query"],
          permission="read", category="files", handler=lambda a, c: files.search(a["query"], a.get("path", "")))
        S("file_list", "List Files", "List a workspace directory",
          {"path": {"type": "string"}}, [], permission="read", category="files",
          handler=lambda a, c: files.list_dir(a.get("path", "")))
        S("file_compress", "Compress", "Create a ZIP archive",
          {"source": {"type": "string"}, "archive_path": {"type": "string"}}, ["source", "archive_path"],
          permission="write", category="files", handler=lambda a, c: files.compress(a["source"], a["archive_path"]))
        S("file_extract", "Extract Archive", "Extract a ZIP archive safely",
          {"archive_path": {"type": "string"}, "dest_dir": {"type": "string"}}, ["archive_path", "dest_dir"],
          permission="write", category="files", handler=lambda a, c: files.extract(a["archive_path"], a["dest_dir"]))
        S("file_generate", "Generate Document", "Generate DOCX, XLSX, PDF, MD, TXT or ZIP deliverable",
          {"kind": {"type": "string"}, "filename": {"type": "string"}, "content": {"type": "string"},
           "title": {"type": "string"}}, ["kind", "filename", "content"],
          permission="write", category="files", timeout=60,
          handler=lambda a, c: files.generate_document(a["kind"], a["filename"], a["content"],
                                                        title=a.get("title", "")))

        # --- NextGen on-demand retrieval (context window is a view, not the source of truth)
        def _artifact_read(a, c):
            from app.core.config import DB_PATH
            from app.nextgen.artifacts import ArtifactStore
            return ArtifactStore(str(DB_PATH)).read(
                a["artifact_id"], start_line=int(a.get("start_line") or 1),
                end_line=a.get("end_line"), max_chars=int(a.get("max_chars") or 6000))

        def _artifact_list(a, c):
            from app.core.config import DB_PATH
            from app.nextgen.artifacts import ArtifactStore
            return {"artifacts": ArtifactStore(str(DB_PATH)).list(
                conversation_id=c.get("conversation_id"), run_id=c.get("run_id"),
                limit=int(a.get("limit") or 30))}

        def _events_read(a, c):
            from app.core.config import DB_PATH
            from app.nextgen.eventlog import EventLog
            cid = a.get("conversation_id") or c.get("conversation_id") or ""
            return {"conversation_id": cid, "events": EventLog(str(DB_PATH)).range(
                cid, start_seq=int(a.get("start_seq") or 0),
                end_seq=a.get("end_seq"), limit=int(a.get("limit") or 100))}

        def _memory_search(a, c):
            from app.core.config import DB_PATH
            from app.nextgen.memory import MemoryEngine
            return {"query": a.get("query", ""), "hits": MemoryEngine(str(DB_PATH)).retrieve(
                a.get("query", ""), project_id=c.get("project_id"),
                limit=int(a.get("limit") or 6))}

        def _task_state(a, c):
            from app.core.config import DB_PATH
            from app.nextgen.planner import Planner
            run = a.get("run_id") or c.get("run_id") or ""
            plan = Planner(str(DB_PATH)).load_plan(run)
            return {"run_id": run, "plan": plan}

        S("artifact_read", "Read Artifact",
          "Read a stored artifact by id in line ranges (large tool outputs are saved as artifacts)",
          {"artifact_id": {"type": "string"}, "start_line": {"type": "integer"},
           "end_line": {"type": "integer"}, "max_chars": {"type": "integer"}},
          ["artifact_id"], permission="read", category="nextgen", timeout=20, handler=_artifact_read)
        S("artifact_list", "List Artifacts",
          "List artifacts produced in this conversation/run (path, size, summary, id)",
          {"limit": {"type": "integer"}}, [], permission="read", category="nextgen",
          timeout=15, handler=_artifact_list)
        S("events_read", "Read Conversation Events",
          "Read the append-only event log of a conversation by seq range (older turns never disappear)",
          {"conversation_id": {"type": "string"}, "start_seq": {"type": "integer"},
           "end_seq": {"type": "integer"}, "limit": {"type": "integer"}},
          [], permission="read", category="nextgen", timeout=20, handler=_events_read)
        S("memory_search", "Search Long-term Memory",
          "Hybrid (keyword + vector) search over durable memory of this project",
          {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"],
          permission="read", category="nextgen", timeout=20, handler=_memory_search)
        S("task_state", "Task State",
          "Current persistent plan, step statuses and verification for a run",
          {"run_id": {"type": "string"}}, [], permission="read", category="nextgen",
          timeout=15, handler=_task_state)

        # --- Unlimited Task Ingestion & Continuous Execution (verbatim source re-read)
        S("ingest_status", "Ingestion Status",
          "Show persistent ingestion coverage, chunk statuses and execution state for a task_id",
          {"task_id": {"type": "string"}}, ["task_id"],
          permission="read", category="ingest", timeout=20,
          handler=lambda a, c: _ingest_status(a["task_id"]))
        S("ingest_requirements", "Ingestion Requirements",
          "Return the full extracted requirements ledger with exact source and line-range citations",
          {"task_id": {"type": "string"}, "start": {"type": "integer"}, "limit": {"type": "integer"}},
          ["task_id"], permission="read", category="ingest", timeout=20,
          handler=lambda a, c: _ingest_requirements(a["task_id"], int(a.get("start", 0)), int(a.get("limit", 0))))
        S("ingest_source_lines", "Read Verbatim Source Lines",
          "Re-read exact original lines from an ingested verbatim source (1-based inclusive line range)",
          {"task_id": {"type": "string"}, "source_id": {"type": "string"},
           "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
          ["task_id", "source_id"], permission="read", category="ingest", timeout=20,
          handler=lambda a, c: _ingest_source_lines(a["task_id"], a["source_id"],
                                                    int(a.get("start_line", 1)), int(a.get("end_line", 0))))
        S("ingest_chunk_status", "Set Chunk Status",
          "Mark an ingested chunk status (pending/processing/done/error) in the persistent ledger",
          {"task_id": {"type": "string"}, "chunk_id": {"type": "string"},
           "status": {"type": "string"}}, ["task_id", "chunk_id", "status"],
          permission="write", category="ingest", timeout=20,
          handler=lambda a, c: _ingest_chunk_status(a["task_id"], a["chunk_id"], a["status"]))

        # --- Project tools
        def _proj_path(name: str) -> str:
            # Accept both a project name and an already-qualified workspace path.
            return name if str(name).startswith("projects/") else f"projects/{name}"

        S("project_init", "Initialize Project", "Create a new isolated project directory",
          {"name": {"type": "string"}, "description": {"type": "string"}}, ["name"],
          permission="write", category="project",
          handler=lambda a, c: files.create_dir(_proj_path(a["name"])))
        S("project_generate_files", "Generate Project Files", "Write multiple files into a project",
          {"project": {"type": "string"}, "files": {"type": "object"}}, ["project", "files"],
          permission="write", category="project",
          handler=lambda a, c: [files.write(f"projects/{a['project']}/{k.lstrip('/')}", v, task_id=c.get("run_id"))
                                for k, v in a["files"].items()])
        S("project_install_dependencies", "Install Project Dependencies", "Install dependencies in project folder",
          {"project": {"type": "string"}, "command": {"type": "string"}}, ["project"],
          permission="execute", category="project", timeout=600,
          long=True, step_budget_s=3600.0, handler=lambda a, c: terminal.execute(a.get("command", "npm install"), cwd=f"projects/{a['project']}",
                                                timeout=None, task_id=c.get("run_id"), agent_id=c.get("agent_id")))
        S("project_run_tests", "Run Tests", "Execute project's test command",
          {"project": {"type": "string"}, "command": {"type": "string"}}, [],
          permission="execute", category="project", timeout=300,
          long=True, step_budget_s=3600.0, handler=lambda a, c: terminal.execute(a.get("command", "pytest -q" if (files.resolve(f"projects/{a.get('project','')}", True) / "pytest.ini").exists() else "npm test"),
                                                cwd=f"projects/{a.get('project', '')}", task_id=c.get("run_id"),
                                                agent_id=c.get("agent_id")))
        S("project_build", "Build Project", "Run project's build command",
          {"project": {"type": "string"}, "command": {"type": "string"}}, ["project"],
          permission="execute", category="project", timeout=300,
          long=True, step_budget_s=3600.0, handler=lambda a, c: terminal.execute(a.get("command", "npm run build"), cwd=f"projects/{a['project']}",
                                                task_id=c.get("run_id"), agent_id=c.get("agent_id")))
        S("project_debug", "Debug Project", "Inspect logs and files for debugging",
          {"project": {"type": "string"}}, ["project"], permission="read", category="project",
          handler=lambda a, c: {"files": files.list_dir(f"projects/{a['project']}"),
                                "logs": monitor.recent_logs(30, component=None)})
        S("project_inspect", "Inspect Project", "Inspect project structure",
          {"project": {"type": "string"}}, ["project"], permission="read", category="project",
          handler=lambda a, c: files.list_dir(_proj_path(a["project"])))

        # --- System tools
        S("system_health", "Health Check", "Check system health and component status",
          {}, [], permission="read", category="system",
          handler=lambda a, c: monitor.health())
        S("resource_monitor", "Resource Monitor", "Monitor RAM, CPU, storage and active tasks",
          {}, [], permission="read", category="system",
          handler=lambda a, c: monitor.resources())
        S("disk_usage", "Disk Usage", "Disk usage of m-agent directories",
          {}, [], permission="read", category="system",
          handler=lambda a, c: monitor.disk_usage())
        S("process_status", "Process Status", "List active child processes",
          {}, [], permission="read", category="system",
          handler=lambda a, c: {"processes": terminal.list_processes()})
        S("log_inspect", "Log Inspection", "Inspect recent structured execution logs",
          {"limit": {"type": "integer"}, "component": {"type": "string"}, "level": {"type": "string"}},
          [], permission="read", category="system",
          handler=lambda a, c: monitor.recent_logs(int(a.get("limit", 50)), a.get("component"), a.get("level")))

        # --- MCP management tools
        from app.mcp.client import mcp as mcp_client

        async def _mcp_connect(a, c):
            return await mcp_client.connect(a["server_id"], run_id=c.get("run_id"))

        async def _mcp_call(a, c):
            return await mcp_client.call_tool(a["server_id"], a["tool_name"], a.get("arguments") or {},
                                              run_id=c.get("run_id"), agent_id=c.get("agent_id"))

        S("mcp_connect", "Connect MCP Server", "Connect a configured MCP server and discover its tools",
          {"server_id": {"type": "string"}}, ["server_id"], permission="external_service", category="mcp",
          timeout=45, handler=_mcp_connect)
        S("mcp_list_servers", "List MCP Servers", "List configured MCP servers and discovered tools",
          {}, [], permission="read", category="mcp",
          handler=lambda a, c: {"servers": mcp_client.list()})
        S("mcp_call_tool", "Call MCP Tool", "Call a tool on a connected MCP server",
          {"server_id": {"type": "string"}, "tool_name": {"type": "string"}, "arguments": {"type": "object"}},
          ["server_id", "tool_name"], permission="external_service", category="mcp",
          timeout=60, handler=_mcp_call)

        # --- Skills tools
        S("skill_discover", "Discover Skills", "Find relevant skills by metadata (no full instructions loaded)",
          {"query": {"type": "string"}}, ["query"], permission="read", category="skills",
          handler=lambda a, c: skills.discover(a["query"]))
        S("skill_load", "Load Skill", "Load full skill instructions",
          {"skill_id": {"type": "string"}}, ["skill_id"], permission="read", category="skills",
          handler=lambda a, c: skills.load(a["skill_id"]))
        S("skill_execute", "Execute Skill", "Validate and execute a skill (optionally run a bundled script)",
          {"skill_id": {"type": "string"}, "input": {"type": "string"}, "script": {"type": "string"}},
          ["skill_id"], permission="execute", category="skills", timeout=90,
          handler=lambda a, c: skills.execute(a["skill_id"], input_text=a.get("input", ""),
                                              script=a.get("script", ""), task_id=c.get("run_id"),
                                              agent_id=c.get("agent_id")))
        S("skill_create", "Create Skill", "Create a new validated skill from repeated capability",
          {"name": {"type": "string"}, "description": {"type": "string"}, "instructions": {"type": "string"}},
          ["name"], permission="write", category="skills",
          handler=lambda a, c: skills.create(a["name"], a.get("description", ""), a.get("instructions", "")))
        S("skill_validate", "Validate Skill", "Validate a skill's metadata and scripts",
          {"skill_id": {"type": "string"}}, ["skill_id"], permission="read", category="skills",
          handler=lambda a, c: skills.validate_folder(__import__("pathlib").Path(skills._path(a["skill_id"]))))
        S("skill_test", "Test Skill", "Non-destructive skill test",
          {"skill_id": {"type": "string"}, "input": {"type": "string"}}, ["skill_id"],
          permission="read", category="skills", handler=lambda a, c: skills.test(a["skill_id"], a.get("input", "")))

        # --- Memory tools
        from app.memory.recall import search as chat_recall_search
        S("chat_recall", "Search Past Chats", "Find relevant facts from previous conversations",
          {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"],
          permission="read", category="memory",
          handler=lambda a, c: chat_recall_search(
              a["query"], exclude_conversation_id=c.get("conversation_id"),
              limit=int(a.get("limit", 4))))
        S("memory_add", "Save Memory", "Persist useful context to memory",
          {"category": {"type": "string", "enum": list(memory.CATEGORIES)}, "content": {"type": "string"},
           "importance": {"type": "number"}, "tags": {"type": "array", "items": {"type": "string"}}},
          ["content"], permission="write", category="memory",
          handler=lambda a, c: memory.add(a.get("category", "long_term"), a["content"],
                                          project_id=c.get("project_id"), tags=a.get("tags"),
                                          importance=float(a.get("importance", 0.5))))
        S("memory_search", "Search Memory", "Retrieve relevant memories",
          {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"],
          permission="read", category="memory",
          handler=lambda a, c: memory.retrieve(a["query"], project_id=c.get("project_id"),
                                               limit=int(a.get("limit", 6))))
        S("memory_list", "List Memory", "List stored memories",
          {"category": {"type": "string"}, "limit": {"type": "integer"}}, [],
          permission="read", category="memory",
          handler=lambda a, c: memory.list(category=a.get("category"), project_id=c.get("project_id"),
                                           limit=int(a.get("limit", 50))))

        # Clause 1: long tools explicitly flagged in the registry (detached job path).
        long_specs = [
            ("scan", "Long Network/Host Scan", "Run a long scan as a detached job",
             {"command": {"type": "string"}}, ["command"]),
            ("install", "Long Package Install", "Install packages/build dependencies as a detached job",
             {"command": {"type": "string"}}, ["command"]),
            ("build", "Long Build", "Compile/build a project as a detached job",
             {"command": {"type": "string"}}, ["command"]),
            ("deploy", "Long Deployment", "Deploy a service as a detached job",
             {"command": {"type": "string"}}, ["command"]),
            ("test-suite", "Long Test Suite", "Run a full test suite as a detached job",
             {"command": {"type": "string"}}, ["command"]),
            ("dataset", "Long Dataset Operation", "Prepare/process a dataset as a detached job",
             {"command": {"type": "string"}}, ["command"]),
            ("clone_large", "Large Clone", "Clone a large repository as a detached job",
             {"command": {"type": "string"}}, ["command"]),
        ]
        for _tid, _name, _desc, _props, _req in long_specs:
            S(_tid, _name, _desc, _props, _req, permission="execute", category="terminal",
              timeout=int(getattr(config, "RUNTIME_MAX_WALL_CLOCK_S", 3600)),
              long=True, step_budget_s=3600.0,
              handler=lambda a, c: terminal.execute(
                  a["command"] if str(a.get("command") or "").strip()
                  else ({"install": "apt-get install -y", "build": "npm run build",
                         "test-suite": "pytest -q", "dataset": "echo dataset",
                         "clone_large": "git clone", "deploy": "systemctl restart app",
                         "scan": "nmap -sV"}.get(_tid, "true")),
                  timeout=a.get("timeout"), background=True,
                  task_id=c.get("run_id"), agent_id=c.get("agent_id"),
                  conversation_id=c.get("conversation_id")))

        from app.tools.expansion import register_expansion_tools
        register_expansion_tools(self)


registry = ToolRegistry()
