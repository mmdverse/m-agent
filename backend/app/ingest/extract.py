"""Full-fidelity requirement extraction from verbatim chunks.

Every chunk is sent in full to the model (split further only if the provider
rejects the request size). Requirements are stored with exact source line
citations and verbatim quotes; the original chunk remains re-readable forever.
Summaries are context management artifacts, never replacements for the source.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.ingest.budget import ModelCapacity, estimate_tokens, split_text_to_budget
from app.ingest.chunks import split_to_lines
from app.providers.errors import ContextOverflowError, OutputCapError, RequestTooLargeError

logger = logging.getLogger("magent.ingest.extract")

EXTRACT_SYSTEM = (
    "You extract a COMPLETE, lossless requirements ledger from a numbered excerpt of a "
    "project specification. Return ONLY valid JSON: "
    '{"requirements":[{"text":"...","kind":"feature|constraint|exception|dependency|acceptance|architecture",'
    '"start_line":123,"end_line":124,"verbatim_quote":"...","depends_on":[],"priority":"high|medium|low"}]}. '
    "Rules: (1) capture EVERY requirement, limitation, exception, condition, dependency and "
    "acceptance criterion in the excerpt — do not summarize or omit details; "
    "(2) line numbers are ABSOLUTE in the original file, copied from the 'L<number>| ' prefixes; "
    "(3) verbatim_quote must be exact text from the excerpt; "
    "(4) no invented requirements; (5) if there are no requirements, return "
    '{"requirements":[]}. Persian, English and mixed content are all valid.'
)

DETECTORS = re.compile(
    r"(?i)\b(must|shall|should|required|requirement|constraint|exception|unless|"
    r"only if|dependent|depends on|acceptance|criteria|deadline|limit|"
    r"باید|می\u200cبایست|الزام|محدودیت|استثنا|مگر|شرط|وابسته|پذیرش|معیار|تضمین)\b|^\s*(?:\d+[.)]|[-*])\s+"
)


def numbered_chunk(chunk: dict, text: str) -> str:
    """Prefix every line with its absolute line number so citations are exact."""
    start = int(chunk.get("start_line") or 1)
    return "".join(f"L{i} | {line}" for i, line in enumerate(split_to_lines(text), start=start))


def _parse_requirements(raw: str, chunk: dict) -> list[dict]:
    s = str(raw or "").strip()
    m = re.search(r"\{[\s\S]*\}", s)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
    except (ValueError, TypeError):
        return []
    items = obj.get("requirements") if isinstance(obj, dict) else None
    if not isinstance(items, list):
        return []
    start = int(chunk.get("start_line") or 1)
    end = int(chunk.get("end_line") or start)
    sid = str(chunk.get("source_id") or "")
    out = []
    for it in items:
        if not isinstance(it, dict) or not str(it.get("text") or "").strip():
            continue
        sl = int(it.get("start_line") or start)
        el = int(it.get("end_line") or sl)
        sl = max(start, min(end, sl))
        el = max(sl, min(end, el))
        out.append({
            "text": str(it["text"]).strip()[:4000],
            "kind": str(it.get("kind") or "feature").strip()[:40],
            "source": sid,
            "start_line": sl,
            "end_line": el,
            "verbatim_quote": str(it.get("verbatim_quote") or "")[:2000],
            "depends_on": [str(x) for x in (it.get("depends_on") or []) if str(x).strip()][:20],
            "priority": str(it.get("priority") or "medium").strip()[:20],
            "extraction": "model",
        })
    return out


def deterministic_requirements(chunk: dict, text: str) -> list[dict]:
    """Line-accurate local extractor: never drops lines when a model is unavailable."""
    start = int(chunk.get("start_line") or 1)
    sid = str(chunk.get("source_id") or "")
    out = []
    for offset, line in enumerate(split_to_lines(text), start=start):
        body = line.rstrip("\r\n")
        if not body.strip() or body.lstrip().startswith("#"):
            continue
        if DETECTORS.search(body):
            out.append({
                "text": body.strip()[:4000], "kind": "feature", "source": sid,
                "start_line": offset, "end_line": offset, "verbatim_quote": body.strip()[:2000],
                "depends_on": [], "priority": "medium", "extraction": "deterministic",
            })
    return out


async def extract_chunk(
    *,
    client: Any,
    model_id: str,
    chunk: dict,
    text: str,
    store: Any,
    capacity: ModelCapacity | None = None,
) -> list[dict]:
    """Process one chunk verbatim; recursively split on 400/413 without losing text."""
    capacity = capacity or ModelCapacity(input_tokens=32000, output_tokens=4096, source="fallback")
    cid = str(chunk.get("id") or f"{chunk.get('source_id', '')}:{int(chunk.get('index', 0)):06d}")
    _all = getattr(store, "state", {}).get("chunks", {})
    _stored = _all.get(cid) or next((c for c in _all.values()
                                     if c.get("sha256") and c.get("sha256") == chunk.get("sha256")), {})
    cid = str(_stored.get("id") or cid)
    sid = str(chunk.get("source_id") or _stored.get("source_id") or cid.split(":", 1)[0])
    to_process = [({**_stored, **chunk, "id": cid, "source_id": sid}, text)]
    collected: list[dict] = []
    cap_retries = 0
    while to_process:
        c, body = to_process.pop(0)
        store.set_chunk_status(c["id"], "processing")
        prompt = numbered_chunk(c, body)
        system_tokens = estimate_tokens(EXTRACT_SYSTEM)
        available = max(1024, capacity.input_tokens - system_tokens - capacity.output_tokens - 800)
        # Pre-split proactively only when clearly above measured capacity.
        if estimate_tokens(prompt) > available:
            halves = split_text_to_budget(body, max(256, available // 2))
            if len(halves) > 1:
                # Preserve absolute line numbers when splitting further.
                sub = _chunk_text_safe(body, capacity=capacity)
                to_process = [({
                    **c, "index": f"{c['index']}.{i}", "start_line": c["start_line"] + s.start_line - 1,
                    "end_line": c["start_line"] + s.end_line - 1, "id": c["id"],
                }, s.text) for i, s in enumerate(sub)] + to_process
                continue
        try:
            reply = await client.chat(
                model_id,
                [{"role": "system", "content": EXTRACT_SYSTEM},
                 {"role": "user", "content": prompt}],
                temperature=0.0, max_tokens=capacity.output_tokens,
            )
            got = _parse_requirements((reply.get("content") or ""), c)
            if not got:
                # Never lose a clause just because the model returned prose instead of JSON.
                got = deterministic_requirements(c, body)
            store.set_chunk_status(c["id"], "done", model=model_id, requirements=len(got))
            collected.extend(got)
        except OutputCapError as exc:
            # Provider rejected max_tokens: lower the output budget and retry the
            # exact same verbatim chunk without dropping any input.
            capacity = capacity.narrow(0.6, "OutputCapError")
            to_process.insert(0, (c, body))
            logger.warning("ingest_output_cap_retry chunk=%s error=%s cap=%s",
                           c["id"], exc, capacity.report())
            cap_retries += 1
            if cap_retries > 12:
                store.set_chunk_status(c["id"], "failed", error=str(exc))
                collected.extend(deterministic_requirements(c, body))
        except (ContextOverflowError, RequestTooLargeError) as exc:
            # Provider refused size: split verbatim into smaller line-preserving pieces.
            capacity = capacity.narrow(0.6, type(exc).__name__)
            sub = _chunk_text_safe(body, capacity=capacity)
            if len(sub) > 1:
                logger.warning("ingest_overflow_split chunk=%s error=%s parts=%d", c["id"], exc, len(sub))
                base_line = int(c["start_line"])
                to_process = [({
                    **c, "index": f"{c['index']}.{i}",
                    "start_line": base_line + s.start_line - 1,
                    "end_line": base_line + s.end_line - 1,
                    "id": c["id"],
                }, s.text) for i, s in enumerate(sub)] + to_process
                continue
            # Single line larger than provider cap: split on char boundaries, still lossless.
            parts = split_text_to_budget(body, max(256, available // 2))
            if len(parts) > 1:
                # Handle char-split parts explicitly with same line citation;
                # keep remaining queued chunks intact.
                for i, p in enumerate(parts):
                    store.set_chunk_status(c["id"], "processing")
                    try:
                        r = await client.chat(
                            model_id,
                            [{"role": "system", "content": EXTRACT_SYSTEM},
                             {"role": "user", "content": numbered_chunk(c, p)}],
                            temperature=0.0, max_tokens=capacity.output_tokens)
                        got = _parse_requirements(r.get("content") or "", c) or deterministic_requirements(c, p)
                        collected.extend(got)
                    except Exception as e2:
                        logger.exception("ingest_char_split_failed chunk=%s part=%s", c["id"], i)
                        collected.extend(deterministic_requirements(c, p))
                store.set_chunk_status(c["id"], "done", model=model_id, requirements=len(collected))
                break
            store.set_chunk_status(c["id"], "failed", error=str(exc))
            collected.extend(deterministic_requirements(c, body))
        except Exception as exc:
            logger.exception("ingest_chunk_model_failed chunk=%s model=%s", c["id"], model_id)
            store.set_chunk_status(c["id"], "failed", error=str(exc))
            collected.extend(deterministic_requirements(c, body))
    return collected


def _chunk_text_safe(text: str, capacity: ModelCapacity | None = None) -> list:
    from app.ingest.chunks import chunk_text
    max_chars = 6000 if capacity is None else max(512, min(6000, int(capacity.input_tokens * 0.5)))
    return chunk_text(text, chunk_lines=60, chunk_chars=max_chars)
