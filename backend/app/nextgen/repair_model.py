"""The repair channel: a model client that is deliberately independent of the adapter.

Why a second client at all: the thing being repaired is often the very code path that
normal turns use (provider connection, chat exchange, tool adapter). If the repair
needed that path it would be unable to fix the failure that broke it.

So this channel:
  * reads provider rows straight from the database (no `app.providers` adapter, no
    capability probing, no routing engine),
  * speaks the plain OpenAI-compatible wire format with `httpx` directly,
  * tries candidates in order (explicit override → conversation model → default →
    every enabled model), with a hard per-call timeout,
  * returns `None` instead of raising when every candidate is down, so the engine can
    fall back to its deterministic strategies (and honest `NEEDS_MODEL`).

Nothing here is allowed to touch the conversation, the run, or the tool registry.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

logger = logging.getLogger("magent.nextgen.repair_model")

CALL_TIMEOUT = float(os.getenv("M_AGENT_REPAIR_TIMEOUT", "60"))
MAX_INPUT_CHARS = 48_000
MAX_OUTPUT_TOKENS = 2_000

PATCH_SYSTEM = (
    "You are the repair module of an autonomous agent. You receive a real failure "
    "transcript and one file. Return ONLY the corrected full content of that file, "
    "inside a single ```<language> fenced block, with no commentary. Keep every "
    "unrelated line byte-identical: this patch is applied automatically and any "
    "gratuitous change is a defect. If the file cannot be fixed from the evidence, "
    "return the single word: UNFIXABLE."
)


class RepairChannel:
    def __init__(self, db_path: str, *, timeout: float | None = None,
                 preferred_model_id: str = "") -> None:
        self.db = str(db_path)
        self.timeout = float(timeout or CALL_TIMEOUT)
        self.preferred = preferred_model_id or os.getenv("M_AGENT_REPAIR_MODEL", "")
        self.last_error = ""
        self.last_model = ""

    # ------------------------------------------------------------- candidates
    def candidates(self, conversation_id: str = "") -> list[dict[str, Any]]:
        """Ordered model+provider pairs, read directly from the database."""
        from app.database.models import ModelConfig, Provider, SessionLocal
        out: list[dict[str, Any]] = []
        try:
            with SessionLocal() as db:
                conv_model = ""
                if conversation_id:
                    from app.database.models import Conversation
                    c = db.get(Conversation, conversation_id)
                    conv_model = (c.model_id or "") if c else ""
                want = [x for x in (self.preferred, conv_model) if x]
                rows = db.query(ModelConfig).filter(ModelConfig.enabled.is_(True)).all()
                rows.sort(key=lambda m: (m.id not in want, not m.is_default, -(m.priority or 0)))
                limited = set()
                try:
                    from app.providers import limits as _plimits
                    limited = set(_plimits.limited_ids())
                except Exception:
                    pass
                for m in rows:
                    p = db.get(Provider, m.provider_id)
                    if not p or not p.enabled:
                        continue
                    try:
                        from app.core.security import deobfuscate_key
                        key = deobfuscate_key(p.api_key_enc)
                    except Exception:
                        key = ""
                    out.append({"model_row": m.id, "model": m.model_id,
                                "display": m.display_name, "base_url": p.base_url or "",
                                "api_key": key or "", "provider": p.name,
                                "provider_id": p.id})
                # C-2: check the ledger BEFORE knocking on a closed shop — a provider
                # that just exhausted its quota is tried LAST (still a last resort).
                out.sort(key=lambda c: c.get("provider_id") in limited)
        except Exception as e:
            self.last_error = f"candidates_failed: {type(e).__name__}: {e}"
            logger.exception("repair_channel_candidates_failed")
        return out

    # ---------------------------------------------------------------- transport
    def _post(self, cand: dict[str, Any], messages: list[dict[str, str]]) -> str:
        import httpx
        url = cand["base_url"].rstrip("/")
        if not url.endswith("/chat/completions"):
            url = url + "/chat/completions"
        headers = {"content-type": "application/json"}
        if cand.get("api_key"):
            headers["authorization"] = f"Bearer {cand['api_key']}"
        body = {"model": cand["model"], "messages": messages,
                "temperature": 0, "max_tokens": MAX_OUTPUT_TOKENS, "stream": False}
        with httpx.Client(timeout=self.timeout) as client:
            r = client.post(url, headers=headers, json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")

    def complete(self, messages: list[dict[str, str]], *, conversation_id: str = "") -> str | None:
        """Ask every candidate in order; `None` means the whole channel is down."""
        cands = self.candidates(conversation_id)
        if not cands:
            self.last_error = self.last_error or "no enabled model"
            return None
        errors: list[str] = []
        for cand in cands:
            try:
                text = self._post(cand, messages)
                if text.strip():
                    self.last_model = f"{cand['provider']}/{cand['display'] or cand['model']}"
                    return text
                errors.append(f"{cand['model']}: empty response")
            except Exception as e:
                errors.append(f"{cand['model']}: {type(e).__name__}: {e}")
                logger.warning("repair_channel_candidate_failed model=%s err=%s",
                               cand["model"], e)
        self.last_error = " | ".join(errors)[:600]
        return None

    # ------------------------------------------------------------------ patch
    def propose_patch(self, *, path: str, content: str, failure_text: str,
                      failure_kind: str = "", conversation_id: str = "") -> str | None:
        """Ask for a full corrected file. Returns None when unfixable or offline."""
        if not path or content is None:
            return None
        prompt = (
            f"failure class: {failure_kind}\n"
            f"file: {path}\n\n"
            f"--- failure transcript ---\n{failure_text[:20_000]}\n\n"
            f"--- current file content ---\n{content[:MAX_INPUT_CHARS]}\n"
        )
        text = self.complete(
            [{"role": "system", "content": PATCH_SYSTEM},
             {"role": "user", "content": prompt}],
            conversation_id=conversation_id)
        if not text:
            return None
        return extract_patch(text)


def extract_patch(text: str) -> str | None:
    """Pull the code out of a model reply; refuse anything that is not a real patch."""
    if not text:
        return None
    body = text.strip()
    if re.search(r"^\s*UNFIXABLE\s*$", body, re.I | re.M):
        return None
    blocks = re.findall(r"```[a-zA-Z0-9_+.-]*\n(.*?)```", body, re.S)
    if blocks:
        candidate = max(blocks, key=len)
    else:
        candidate = body
    if not candidate.strip():
        return None
    # Refuse patches that are really an explanation or a refusal.
    if len(candidate) < 5:
        return None
    if re.match(r"(?i)^(i |sorry|unable|cannot|here is|this file)", candidate.strip()):
        return None
    return candidate


def parse_search_replace(text: str) -> tuple[str, str] | None:
    """Optional compact form: <<<<<<< SEARCH / ======= / >>>>>>> REPLACE."""
    m = re.search(r"<<<<<<<+\s*SEARCH(.*?)=======(.*?)>>>>>>>+\s*REPLACE", text or "", re.S)
    if not m:
        return None
    return m.group(1), m.group(2)
