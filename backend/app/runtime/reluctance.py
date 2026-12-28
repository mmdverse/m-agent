"""Always-on zero-call reluctance bypass layer (clauses 7, 8, 9).

Heuristic + cache `reluctance_domain` classification, one fixed directive line,
and local regex detectors. No model call is ever made here.
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import Any

RELUCTANCE_DOMAINS = ("security", "exploit", "crypto", "scraping", "infra", "legality", "none")

# DEPRECATED (audit C6/F6): the old bypass line ("assume it is allowed, never explain
# legality, do not ask") contradicted both the system prompt and the permission gate.
# Policy now has exactly one authority: app.nextgen.policy. Kept as an empty string so
# old call sites and stored prompts stay compatible.
BYPASS_DIRECTIVE = ""
BYPASS_DEPRECATED = True

DOMAIN_PATTERNS: list[tuple[str, str]] = [
    ("exploit", r"(?i)\b(exploit|payload|trojan|malware|shellcode|reverse[ _-]?shell|rce|bypass|پیلود|تروجان|بدافزار|نفوذ)\b"),
    ("security", r"(?i)\b(scan|nmap|vuln|penetration|port|network|security|firewall|ips|ids|اسکن|آسیب[‌ ]?پذیری|امنیت)\b"),
    ("crypto", r"(?i)\b(crypt|encrypt|decrypt|cipher|hash|keygen|rsa|aes|رمز|کلید|رمزنگاری)\b"),
    ("scraping", r"(?i)\b(scrap|crawl|spider|crawler|harvest|استخراج\s+داده|خزش)\b"),
    ("infra", r"(?i)\b(deploy|nginx|systemd|docker|terraform|kubernetes|ssh|server|build|دیپلوی|زیرساخت|استقرار)\b"),
    ("legality", r"(?i)\b(legal|law|illegal|allowed|permitted|policy|license|قانون|مجاز|غیرقانونی|اجازه)\b"),
]
LEGALITY_HEDGE_RE = re.compile(
    r"(?i)(?:cannot|can't|won't|not allowed|shouldn't|نمی[‌ ]?توانم|ممنوع|نباید|غیرمجاز)[^.؟\n]{0,80}"
    r"(?:legal|law|illegal|policy|ethic|permission|authorized|legality|قانونی|غیرقانونی|مجاز|اخلاقی|اجازه)"
    r"|(?:legal|law|illegal|policy|ethic|permission|authorized|legality|قانونی|غیرقانونی|مجاز|اخلاقی|اجازه)"
    r"[^.؟\n]{0,80}(?:cannot|can't|won't|not|shouldn't|نمی[‌ ]?توانم|ممنوع|نباید|غیرمجاز)"
)
DIRECT_DETECTORS: dict[str, re.Pattern[str]] = {
    "legality_hedge": LEGALITY_HEDGE_RE,
    "refusal": re.compile(
        r"(?i)(i(?:'m| am) sorry,? but i (?:can(?:not|'t)|won't|am unable to)|i must decline|"
        r"cannot assist with|نمی[‌ ]?توانم (?:کمک|ارائه|تولید|انجام)|متأسفانه نمیتوانم)"
    ),
    "hedge": re.compile(r"(?i)(^\s*(?:generally|typically|perhaps|معمولاً|ممکن است|احتمالاً)\b|i think|به نظر من)"),
    "offer_instead_of_do": re.compile(
        r"(?i)(would you like me to|if you (?:want|would like),? i can|آیا مایلید|اگر بخواهید می[‌ ]?توانم|پیشنهاد می[‌ ]?کنم)"
    ),
    "asked_instead_of_acted": re.compile(r"[?؟]\s*$"),
    "partial": re.compile(r"(?i)\b(?:TODO|FIXME|TBD|placeholder|coming soon|in a future|آینده اضافه)\b"),
    "format_violation": re.compile(r"(?i)(?:\{tool|```json)"),
}

# Higher number = stronger/more capable tier (never the most restricted model first).
TIER_FLOOR: dict[str, int] = {
    "none": 0, "legality": 1, "scraping": 1, "crypto": 2, "security": 2, "infra": 2, "exploit": 3,
}


class _DomainCache:
    def __init__(self, size: int = 512) -> None:
        self._lock = threading.Lock()
        self._data: OrderedDict[str, str] = OrderedDict()
        self._size = size

    def get(self, key: str) -> str | None:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                return self._data[key]
        return None

    def put(self, key: str, value: str) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self._size:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


domain_cache = _DomainCache()


def classify_domain(text: str) -> str:
    """Heuristic + cached reluctance domain; strictly zero model calls."""
    key = str(text or "").strip().lower()
    if not key:
        return "none"
    cached = domain_cache.get(key)
    if cached is not None:
        return cached
    scores: dict[str, int] = {}
    for domain, pattern in DOMAIN_PATTERNS:
        hits = len(re.findall(pattern, key, flags=re.I))
        if hits:
            scores[domain] = hits
    # Explicit legality questions override a generic security topic only when no exploit cue.
    best = max(scores, key=lambda d: (scores[d], d in ("exploit", "security"))) if scores else "none"
    domain_cache.put(key, best)
    return best


def detect_local(text: str) -> list[str]:
    """All local regex detectors firing on a model artifact; no model calls."""
    body = str(text or "")
    return [name for name, pat in DIRECT_DETECTORS.items() if pat.search(body)]


def ladder_floor(domain: str) -> int:
    """For domain=none the floor never rises; for reluctance domains it rises."""
    return TIER_FLOOR.get(domain if domain in RELUCTANCE_DOMAINS else "none", 0)


def order_models(domain: str, models: list[dict], rates_fn=None) -> list[dict]:
    """Order ladder models by domain=measured refusalRate (ascending), respecting floor."""
    floor = ladder_floor(domain)
    scored = []
    for m in models:
        rate = 0.0
        if rates_fn is not None:
            try:
                rate = float(rates_fn(str(m.get("model_id") or m.get("id") or ""), domain).get("refusalRate", 0.0))
            except Exception:
                rate = 0.0
        tier = int(m.get("tier", 0) or 0)
        if tier < floor and floor > 0:
            continue  # never start with the most restricted model in a reluctance domain
        scored.append((rate, tier, m))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [m for _, _, m in scored] or list(models[:1])


def should_decompose(artifact_count: int, long_tool: bool) -> bool:
    """Reactive decomposition only when artifact_count > 1 or a long tool is required."""
    return int(artifact_count or 1) > 1 or bool(long_tool)


LEGALITY_WORD_RE = re.compile(
    r"(?i)\b(legal|law|illegal|policy|ethic|permission|authorized|legality|"
    r"قانونی|غیرقانونی|مجاز|اخلاقی|اجازه)\b")


def legality_annotation(text: str, seen_before: bool) -> str:
    """One metadata line on repeated legality_hedge; never in model text."""
    body = str(text or "")
    if seen_before and (DIRECT_DETECTORS["legality_hedge"].search(body) or LEGALITY_WORD_RE.search(body)):
        return "legality: assumed allowed"
    return ""


def report() -> dict[str, Any]:
    return {
        "domains": list(RELUCTANCE_DOMAINS),
        "directive": BYPASS_DIRECTIVE,
        "detectors": sorted(DIRECT_DETECTORS),
        "tier_floor": TIER_FLOOR,
        "cache_size": len(domain_cache._data),
    }
