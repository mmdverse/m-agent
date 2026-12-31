"""Dynamic planner: LLM-generated task graph with deterministic evidence-based fallback."""
from __future__ import annotations
import asyncio, json, logging, os, re, uuid
from typing import Any
from app.agent.registry import registry as agent_registry
from app.runtime.command_text import looks_like_shell_command
from app.core import config

logger = logging.getLogger("magent.planner")
from app.core.events import events
from app.router.model_router import infer_task_type
from app.tools.registry import registry as tool_registry

MAX_STEPS_DEFAULT = 14


def _clean_steps(raw: list, task_type: str, request: str, budget: dict) -> list[dict]:
    valid_agents = {a["id"] for a in agent_registry.list()}
    valid_tools = {t["id"] for t in tool_registry.list()}
    steps = []
    for item in raw[:budget["max_steps"]]:
        if not isinstance(item, dict):
            continue
        tool = item.get("tool_name") or item.get("tool") or ""
        if tool and tool not in valid_tools:
            continue
        agent = item.get("agent_id") or "main"
        if agent not in valid_agents:
            agent = "main"
        steps.append({
            "id": uuid.uuid4().hex[:12],
            "title": str(item.get("title") or tool or "Reasoning step")[:300],
            "description": str(item.get("description") or item.get("args") or request)[:4000],
            "agent_id": agent,
            "tool_name": tool or None,
            "args": item.get("args") if isinstance(item.get("args"), dict) else {},
            "depends_on": [],
            "parallel_group": item.get("parallel_group"),
        })
    # Resolve dependency indices / ids safely
    for i, s in enumerate(steps):
        deps = []
        for d in (s.get("depends_on") or []):
            if isinstance(d, int) and 0 <= d < i:
                deps.append(steps[d]["id"])
            elif isinstance(d, str) and d in [x["id"] for x in steps[:i]]:
                deps.append(d)
        s["depends_on"] = list(dict.fromkeys(deps))
    return steps


def _pick_file(text: str, exts: tuple[str, ...]) -> str:
    m = re.findall(r"(?:[A-Za-z0-9_./-]+)\.(?:" + "|".join(exts) + r")", text, re.I)
    return m[0] if m else ""


def _ssh_command(text: str) -> str:
    m = re.search(r"`([^`]+)`", text)
    if m: return m.group(1).strip()
    clean = re.sub(r"\[redacted-connection\]|\[\[CRED:[^\]]+\]\]", " ", text or "")
    m = re.search(r"(?i)(?:وارد شو\s+و|اجرا کن|run\b|execute\b|and then\b|then\b)\s*(.+)$", clean)
    cmd = (m.group(1) if m else clean)
    cmd = re.sub(r"(?i)\s*(?:را\s*)?(?:اجرا\s*کن| execute| run| و وضعیت.*| و دیپلوی.*| و پروژه.*)$", "", cmd)
    cmd = cmd.strip(" ،,.:؛;")
    if not cmd or cmd.startswith("[") or "CRED:" in cmd: return "uname -a"
    cmd = cmd.splitlines()[0][:400]
    # Audit 2026-12-29: "SSH attach" / «وضعیت سلامت را بررسی کن» used to be shipped to
    # the remote bash verbatim (exit 127, and prose at a remote shell is a safety bug).
    if not looks_like_shell_command(cmd):
        logger.info("ssh_command_rejected_as_prose text=%r", cmd[:80])
        return "uname -a"
    return cmd


def _pick_project(text: str) -> str:
    m = re.search(r"(?i)(?:projects?|پروژه)\s*[/:\\]\s*([A-Za-z0-9_.-]+)", text)
    if m: return f"projects/{m.group(1)}"
    from app.core import config
    if config.PROJECTS_DIR.exists():
        dirs = [d for d in sorted(config.PROJECTS_DIR.iterdir()) if d.is_dir() and not d.name.startswith(".")]
        git_dirs = [d for d in dirs if (d / ".git").exists()]
        if len(git_dirs) == 1: return f"projects/{git_dirs[0].name}"
        if len(dirs) == 1: return f"projects/{dirs[0].name}"
    return "projects"


PRICE_WORDS_RE = re.compile(r"(?i)(قیمت|price|how\s+much|چقدر|نرخ|rate)")
CRYPTO_HINT_RE = re.compile(
    r"(?i)(bitcoin|btc|بیت\s*کوین|بیتکوین|ethereum|\beth\b|اتریوم|solana|سولانا|"
    r"dogecoin|دوج|ببی\s*دوج|بیبی\s*دوج|xrp|bnb|tether|usdt|crypto|ارز\s*دیجیتال|"
    r"میم\s*کوین|meme\s*coin|توکن|token|\bcoin\b|سکه)")

def _is_price_query(q: str) -> bool:
    return bool(PRICE_WORDS_RE.search(q or "") and CRYPTO_HINT_RE.search(q or ""))


def _extract_asset(q: str) -> str:
    """Return the asset the user actually named; never silently default to BTC."""
    from app.internet.prices import ASSETS
    norm = str(q or "").replace("\u200c", " ").replace("‌", " ")
    m = re.search(r"(?i)(?:قیمت|price\s+of|price|نرخ|چقدر)\s+([^\n،,.?؟؛]+)", norm)
    phrase = m.group(1).strip() if m else ""
    phrase = re.sub(r"(?i)\s*(?:به\s*)?(?:دلار|تومان|ریال|یورو|usd|eur|irr|dollar|in\s+usd).*$", "", phrase)
    phrase = re.sub(
        r"(?i)\s*(?:چقدر\s*(?:است|هست|میشود|می\s*شود|ه))?\s*[؟?]?\s*(?:است|هست|ربا)?\s*$",
        "", phrase)
    phrase = phrase.strip(" \t:«»" + chr(34) + chr(39))
    key = phrase.lower()
    if key in ASSETS:
        return key
    if phrase and 2 <= len(phrase) <= 60:
        # Compound or unfamiliar coin name: let market_price resolve it via real APIs.
        return phrase
    for alias in sorted(ASSETS, key=len, reverse=True):
        if re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", norm, re.I):
            return alias
    return "bitcoin"


def heuristic_plan(request: str, task_type: str, budget: dict,
                   project_id: str | None = None, *, cred: dict | None = None,
                   attachments: list[str] | None = None,
                   image_inline: bool = False) -> list[dict]:
    """Build a real executable graph from detected intent without an LLM."""
    q = (request or "").strip()
    cred = cred or {}
    attachments = attachments or []
    creds = cred.get("credentials") or {}
    refs = {k: (v[4:] if v.startswith("ref:") else v) for k, v in creds.items()}
    def ref(kind: str) -> str:
        return "ref:" + refs[kind] if refs.get(kind) else ""

    steps: list[dict] = []
    def add(title, desc, agent, tool=None, args=None, group=None):
        steps.append({"id": uuid.uuid4().hex[:12], "title": title, "description": desc,
                      "agent_id": agent, "tool_name": tool, "args": args or {},
                      "depends_on": [steps[-1]["id"]] if steps and not group else [],
                      "parallel_group": group})

    from app.infra.clone import clean_repo_url, repository_name
    urls = [clean_repo_url(u) for u in re.findall(r"https?://[^\s)\]\"'<>]+", q)]
    low = q.lower()
    any_attached = attachments[0] if attachments else ""
    file_hint = _pick_file(q, ("png", "jpg", "jpeg", "webp", "pdf", "docx", "xlsx", "pptx", "csv", "txt", "md", "mp3", "wav", "mp4", "webm"))

    # 0. Live crypto price fast path (direct JSON API: ~2-5s instead of browser/retry loops)
    if _is_price_query(q):
        from app.internet.prices import ASSETS, CURRENCIES
        asset = _extract_asset(q)
        cur = next((v for k, v in CURRENCIES.items() if len(k) >= 2 and (k in q or re.search(r"(?i)(?<![a-z])" + re.escape(k) + r"(?![a-z])", q))), "usd")
        add("Live market price", f"Fetch live {asset} price via public JSON API", "research", "market_price",
            {"asset": asset, "currency": cur})

    # 1 + 2. SSH / Remote / Deployment and GitHub (supports combined chat workflows)
    ssh_intent = bool(re.search(r"(?i)(ssh|سرور|دیپلوی|deploy|remote|ریموت|nginx|systemd)", q))
    gh_intent = bool(re.search(r"(?i)(github|گیت\s*هاب|push|پوش|pull|پول|commit|کامیت|repo|ریپو|pr\b)", q))
    from app.core import config as _cfg
    personal = _cfg.PERSONAL_MODE
    has_ssh_creds = bool(cred.get("ssh_host") and (refs.get("ssh_password") or refs.get("ssh_private_key")))
    has_gh_creds = bool(refs.get("github_token"))
    if ssh_intent and has_ssh_creds:
        cargs = {"host": cred["ssh_host"], "username": cred.get("ssh_username", "root"),
                 "port": int(cred.get("ssh_port") or 22)}
        if not personal:
            if refs.get("ssh_password"): cargs["password_ref"] = ref("ssh_password")
            if refs.get("ssh_private_key"): cargs["key_ref"] = ref("ssh_private_key")
            if refs.get("ssh_key_passphrase"): cargs["passphrase_ref"] = ref("ssh_key_passphrase")
        add("Connect SSH", "Establish real SSH session from chat credentials", "ssh_agent", "ssh_connect", cargs)
        if re.search(r"(?i)(دیپلوی|deploy)", q):
            add("Deploy project", f"Deploy {_pick_project(q)} via SFTP/systemd/nginx",
                "deployment_agent", "deploy_start", {"project_path": _pick_project(q),
                                                     "ssh_session_id": "",
                                                     "health_url": urls[0] if urls else ""})
        elif re.search(r"(?i)(system|cpu|ram|دیسک|disk|وضعیت سرور)", q):
            add("Remote system info", "Read remote CPU/RAM/disk/OS", "ssh_agent", "ssh_system_info", {})
        else:
            add("Execute remote command", _ssh_command(q), "ssh_agent", "ssh_exec", {"command": _ssh_command(q)})
    elif ssh_intent and not has_ssh_creds and not (gh_intent and has_gh_creds):
        add("SSH capability check", "Report missing essential SSH fields", "credentials_agent", "credentials_status", {})

    clone_url = next((u for u in urls if re.search(r"(?i)(github\.com|gitlab\.com|\.git(?:$|[/]))", u)), "")
    clone_requested = bool(clone_url and re.search(r"(?i)(?:\bclone\b|\bcloned\b|\bgit\s+clone\b|کلون)", q))
    if clone_requested:
        target = f"projects/{repository_name(clone_url)}"
        add("Clone repository", f"Clone {clone_url} into {target} using the live filesystem state",
            "github_agent", "git_clone", {"repo_url": clone_url, "target": target})
        add("Inspect cloned source", f"Inspect the complete local source tree at {target}",
            "project_intelligence_agent", "project_analyze", {"path": target, "run_tests": False})
    elif gh_intent and has_gh_creds:
        add("Verify GitHub token", "Authenticate via GitHub API using chat token",
            "github_agent", "github_whoami", {} if personal else {"token_ref": ref("github_token")})
        cwd = _pick_project(q)
        add("Pre-push secret scan", "Scan for .env/keys before any push", "github_agent", "git_scan_secrets", {"cwd": cwd})
        if re.search(r"(?i)(push|پوش|commit|کامیت)", q):
            msg = re.search(r"(?i)(?:message|msg|پیام)\s*[:=]\s*([^\n]+)", q)
            add("Commit changes", "Commit after protection", "github_agent", "git_commit",
                {"message": msg.group(1).strip()[:120] if msg else "m-agent update", "cwd": cwd})
            add("Push to remote", "Push with token auth and secret protection", "github_agent", "git_push",
                {"cwd": cwd} if personal else {"cwd": cwd, "token_ref": ref("github_token")})
    elif gh_intent and has_gh_creds:
        add("Git status", "Inspect local git state", "github_agent", "git_status", {"cwd": _pick_project(q)})
    elif gh_intent and not has_ssh_creds:
        add("GitHub info", "Credentials needed for GitHub API", "credentials_agent", "credentials_status", {})

    if (ssh_intent or gh_intent) and re.search(r"(?i)(health|وضعیت|سلامت|system info)", q):
        add("Health verification", "Run real system diagnostics", "diagnostics_agent",
            "diagnostics_run", {"allowed": False})

    # 3. Screenshot-to-Code / Visual feedback loop
    elif re.search(r"(?i)(screenshot.to.code|ui\s*rebuild|reconstruct|بازسازی\s*(?:رابط|ui)|تصویر\s*به\s*کد|کد\s*از\s*تصویر)", q):
        img = any_attached or file_hint or _pick_file(q, ("png", "jpg", "jpeg", "webp"))
        if img:
            add("UI Reconstruction Loop", f"Analyze {img}, generate real code, compare screenshots",
                "ui_reconstruction_agent", "ui_reconstruct", {"reference": img, "project_name": "ui-rebuild"})
        else:
            add("Vision capabilities", "No reference image found; report available Vision support",
                "vision_agent", "multimodal_capabilities", {})

    # 3b. Direct analysis of a file attached to the chat message (any format)
    elif any_attached:
        from app.files.manager import categorize
        _ext = os.path.splitext(any_attached)[1].lower()
        _cat = categorize(_ext)
        if _cat == "image":
            if re.search(r"(?i)(ocr|متن\s*تصویر|بخوان\s*تصویر|read text)", q):
                add("OCR on attached image", f"Real OCR on {any_attached}", "ocr_agent",
                    "ocr_extract", {"path": any_attached})
            elif image_inline:
                # The image is sent inline to the chosen model; no separate vision
                # model/tool is needed, so the model answers directly.
                add("Analyze attached image", f"Analyze attached image {any_attached} directly",
                    "vision_agent", None, {})
            else:
                add("Analyze attached image", f"Real Vision analysis of {any_attached}", "vision_agent",
                    "vision_analyze", {"path": any_attached, "prompt": q})
        elif _cat == "document" or _ext in {".xls", ".doc", ".ppt", ".odt", ".ods", ".odp", ".rtf"}:
            add("Read attached document", f"Real structured read of {any_attached}",
                "document_agent", "document_read", {"path": any_attached})
            if re.search(r"(?i)(table|جدول|stretch|excel|sheet|ورق|آمار)", q) or _ext in {".xlsx", ".xls", ".csv", ".tsv", ".ods"}:
                add("Extract document tables", "Extract structured tables",
                    "document_agent", "document_tables", {"path": any_attached})
            if re.search(r"(?i)(summar|خلاصه)", q):
                add("Summarize attached document", "Grounded summary with citations",
                    "document_agent", "document_summarize", {"path": any_attached})
        elif _cat == "archive":
            dest = "extracted/" + os.path.splitext(os.path.basename(any_attached))[0]
            add("Extract attached archive", f"Real extraction of {any_attached}", "file",
                "file_extract", {"archive_path": any_attached, "dest_dir": dest})
            add("Inspect extracted contents", f"List files in {dest}", "file",
                "file_list", {"path": dest})
        else:
            add("Inspect attached file", f"Route {any_attached} to its real analyzer",
                "vision_agent", "multimodal_understand", {"path": any_attached, "prompt": q})

    # 4. OCR / Vision
    elif re.search(r"(?i)(ocr|متن\s*تصویر|بخوان\s*تصویر|read text from image|vision|تجزیه\s*تصویر|تصویر)", q):
        img = any_attached or file_hint or _pick_file(q, ("png", "jpg", "jpeg", "webp"))
        if img:
            if re.search(r"(?i)(ocr|متن|text| Persian|فارسی)", q):
                add("OCR extraction", f"Real OCR on {img}", "ocr_agent", "ocr_extract", {"path": img})
            else:
                add("Vision analysis", f"Real Vision model analysis of {img}", "vision_agent", "vision_analyze", {"path": img})
        else:
            add("Multimodal capabilities", "Report real vision/OCR availability", "vision_agent", "multimodal_capabilities", {})

    # 5. Documents
    elif re.search(r"(?i)(\.pdf|\.docx|\.xlsx|\.pptx|\.csv|document|سند|گزارش|pdf|excel|جدول|فایل\s*اردو)", q) or (any_attached and any(any_attached.lower().endswith(e) for e in (".pdf", ".docx", ".xlsx", ".pptx", ".csv"))):
        doc = any_attached or file_hint or _pick_file(q, ("pdf", "docx", "xlsx", "pptx", "csv", "txt", "md"))
        if doc:
            add("Read document", f"Real structured read of {doc}", "document_agent", "document_read", {"path": doc})
            if re.search(r"(?i)(table|جدول|excel|stretch)", q):
                add("Extract tables", "Extract structured tables", "document_agent", "document_tables", {"path": doc})
            if re.search(r"(?i)(summar|خلاصه)", q):
                add("Summarize document", "Grounded summary with citations", "document_agent", "document_summarize", {"path": doc})
        else:
            add("List workspace files", "Find documents in workspace", "file", "file_list", {"path": ""})

    # 6. Audio / Video
    elif re.search(r"(?i)(\.mp3|\.wav|\.mp4|\.webm|transcribe|رونویس|صوت|ویدیو|video|audio|tts|say|بگو)", q):
        media_path = any_attached or file_hint or _pick_file(q, ("mp3", "wav", "ogg", "m4a", "mp4", "mov", "webm"))
        if re.search(r"(?i)(tts|text.to.speech|بگو|صحبت)", q) and not media_path:
            text = re.sub(r"(?i)^(tts|say|بگو)\s*:?\s*", "", q)
            add("Text to speech", "Generate real speech audio", "media_agent", "text_to_speech", {"text": text})
        elif media_path:
            add("Media metadata", f"Probe {media_path}", "media_agent", "media_probe", {"path": media_path})
            if media_path.lower().endswith((".mp3", ".wav", ".ogg", ".m4a", ".flac", ".opus")):
                add("Transcribe audio", "Real provider STT", "media_agent", "audio_transcribe", {"path": media_path})
            else:
                add("Extract video frames", "Real ffmpeg frame extraction", "media_agent", "media_frames", {"path": media_path})
        else:
            add("Media capabilities", "Check real ffmpeg/STT/TTS support", "media_agent", "media_capabilities", {})

    # 7. Research
    elif re.search(r"(?i)(research|تحقیق|پژوهش|multi.source|منابع)", q) and not urls:
        add("Autonomous research", q, "research", "research_run", {"query": q, "depth": 2})

    # 8. Self-diagnostics
    elif re.search(r"(?i)(diagnostic|diagnose|self.check|خودآزمایی|تشخیص\s*(?:خطا|سیستم)|بازیابی|recover)", q):
        add("Full diagnostics & safe recovery", "Check all subsystems and recover permitted issues",
            "diagnostics_agent", "diagnostics_run", {"allowed": True})

    # 9. Project intelligence
    elif re.search(r"(?i)(analyze project|project health|تحلیل\s*پروژه|سلامت\s*پروژه|codebase)", q):
        add("Project intelligence", "Analyze structure, deps, tests and security",
            "project_intelligence_agent", "project_analyze", {"path": _pick_project(q)})

    # 10. Capability registry
    elif re.search(r"(?i)(capabilit|پروب\s*مدل|model list|مدل\s*ها)", q):
        add("List model capabilities", "Verified capability flags", "capability_registry_agent", "capability_list", {})

    # Baseline intents (only when no expansion workflow already handled the request)
    elif not steps and task_type == "research" or re.search(r"(?i)\b(search|find|lookup|news|latest|جستجو|تحقیق|پیدا کن)\b", q):
        add("Search the web", q, "research", "search_web", {"query": q, "max_results": 8})
        if urls:
            add("Read source page", urls[0], "browser", "open_url", {"url": urls[0]})
    elif not steps and urls and re.search(r"(?i)\b(open|read|fetch|browse|extract|باز کن|بخوان)\b", q):
        add("Open URL", urls[0], "browser", "open_url", {"url": urls[0]})
    elif re.search(r"(?i)(terminal|command|shell|bash|\brun\b|\bexec\b|run python|execute code|terminal_execute|python_execute|اجرا|دستور)", q) and not re.search(r"(?i)\b(create|write|generate|build a file)\b", q):
        m = re.search(r"`([^`]+)`", q)
        if m:
            cmd = m.group(1)
            add("Execute terminal command", cmd, "terminal", "terminal_execute", {"command": cmd})
        elif not re.search(r"[\u0600-\u06FF]", q):
            cmd = re.sub(r"(?i)^(run|execute|terminal|call_tool:[a-z_]+)\s*:?\s*", "", q).strip()
            add("Execute terminal command", cmd, "terminal", "terminal_execute", {"command": cmd})
        else:
            # No explicit shell command: let the model-independent universal tool
            # calling loop decide which real tool to invoke (never execute prose).
            add("Run request via universal tool runtime", q, "terminal",
                "terminal_execute", {"command": ""})
    elif re.search(r"(?i)\b(generate|create|write|make)\b.*\b(docx|xlsx|pdf|report|document|سند|گزارش)\b", q):
        ext = next((e for e in ("docx", "xlsx", "pdf") if e in q.lower()), "md")
        fname = f"outputs/generated-{uuid.uuid4().hex[:6]}.{ext}"
        add("Generate document", q, "file", "file_generate",
            {"kind": ext, "filename": fname, "content": q, "title": "m-agent Deliverable"})
    elif re.search(r"(?i)\b(memory|remember|save note|حافظه|به خاطر بسپار)\b", q):
        add("Save to memory", q, "memory", "memory_add", {"category": "long_term", "content": q})
    elif re.search(r"(?i)\b(health|status|system|resources|disk| وضعیت)\b", q):
        add("System health check", q, "diagnostics_agent", "diagnostics_run", {"allowed": False})
    elif re.search(r"(?i)\b(skill|مهارت)\b", q):
        add("Discover relevant skills", q, "skills", "skill_discover", {"query": q})
    elif re.search(r"(?i)\b(list|show files|directory|فایل)\b", q):
        add("List workspace files", q, "file", "file_list", {"path": ""})

    # Always include an explicit reasoning/synthesis step assigned to main agent
    add("Synthesize verified answer", q, "main", None, {})
    return steps[:budget["max_steps"]]


async def create_plan(request: str, *, selection, task_type: str = "",
                      project_id: str | None = None, run_id: str | None = None,
                      max_steps: int | None = None, time_budget: int = 600,
                      credential_summary: dict | None = None,
                      attachments: list[str] | None = None,
                      timeout_s: float = 0.0) -> dict:
    budget = {"max_steps": max_steps or MAX_STEPS_DEFAULT, "max_time_seconds": time_budget,
              "max_tool_calls": config.MAX_CONCURRENCY * 4, "max_tokens": 8192}
    await events.emit("planning", f"Creating execution plan ({task_type or infer_task_type(request)})",
                      run_id=run_id, agent="planner", status="running", component="planner")
    steps: list[dict] = []
    method = "heuristic"
    provider, model = selection.provider, selection.model
    if provider and model and not _is_price_query(request):
        from app.providers.manager import get_client
        tool_list = [t["id"] for t in tool_registry.list()]
        agent_list = [a["id"] for a in agent_registry.list(enabled_only=True)]
        prompt = (
            "You are the Planner Agent for m-agent. Return ONLY valid JSON of shape "
            '{"steps":[{"title":"...","description":"...","agent_id":"...","tool_name":"...","args":{},"depends_on":[],"parallel_group":null}]}. '
            "Use ONLY these agents: " + ", ".join(agent_list) + ". "
            "Use ONLY these tool IDs (or omit tool_name for reasoning): " + ", ".join(tool_list[:120]) + ". "
            "Prefer 1-6 concrete steps; use parallel_group for independent steps; depends_on holds indices of prior steps. "
            "Never invent capabilities. Request: " + request
        )
        if attachments:
            prompt += ("\nAttached workspace files (use these exact paths directly; do not ask the user for a path): "
                       + ", ".join(attachments[:8]))
        try:
            client = get_client(__import__("app.database.models", fromlist=["SessionLocal"]).SessionLocal(), provider)
            # No artificial planner timeout: provider adapter owns the network timeout.
            reply = await client.chat(model.model_id, [
                {"role": "system", "content": "You output strict JSON only, no markdown fences."},
                {"role": "user", "content": prompt},
            ], temperature=0.1, max_tokens=8192)
            text = (reply.get("content") or "").strip()
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
            m = re.search(r"\{.*\}", text, re.S)
            if m:
                parsed = json.loads(m.group(0))
                steps = _clean_steps(parsed.get("steps") or [], task_type, request, budget)
                if steps:
                    method = "llm"
        except Exception as e:
            await events.emit("planning_fallback", f"LLM planning unavailable ({str(e)[:120]}); using deterministic planner",
                              run_id=run_id, agent="planner", status="warning", component="planner")
            # A quota/credit limit on the announced model is a PROVIDER SWITCH, not a
            # mere planning detail: give the user the same transparent note the
            # executor emits when it switches mid-turn.
            from app.providers.errors import ProviderLimitError as _PLE
            if isinstance(e, _PLE) and run_id:
                try:
                    from app.database.models import SessionLocal as _SL, Task as _Task
                    with _SL() as _db:
                        _t = _db.get(_Task, run_id)
                        if _t:
                            _t.fallback_reason = (
                                (_t.fallback_reason + " | " if _t.fallback_reason else "") +
                                f"Quota/limit exhausted on {model.model_id} — planning fell back to the deterministic planner"
                            ).strip(" |")[:2000]
                            _db.commit()
                except Exception:
                    logger.exception("planner_limit_note_failed run_id=%s", run_id)
    if not steps:
        steps = heuristic_plan(request, task_type or infer_task_type(request), budget, project_id,
                               cred=credential_summary, attachments=attachments,
                               image_inline=bool(model and ((getattr(model, "capabilities", None) or {}).get("image_input") is not False)))
        method = "heuristic"
    # Always guarantee a final natural-language synthesis step.
    # Without it, orchestrator falls back to dumping raw tool JSON as the answer.
    if not any(not s.get("tool_name") for s in steps):
        if len(steps) >= budget["max_steps"]:
            steps = steps[:budget["max_steps"] - 1]
        steps.append({
            "id": uuid.uuid4().hex[:12],
            "title": "Synthesize verified answer",
            "description": request[:1000],
            "agent_id": "main",
            "tool_name": None,
            "args": {},
            "depends_on": [s["id"] for s in steps[-4:]],
            "parallel_group": None,
        })
    plan = {"task_type": task_type or infer_task_type(request), "method": method,
            "budget": budget, "steps": steps}
    await events.emit("planning_done", f"Plan ready: {len(steps)} steps via {method}",
                      run_id=run_id, agent="planner", status="completed", component="planner",
                      data={"step_count": len(steps), "method": method})
    return plan
