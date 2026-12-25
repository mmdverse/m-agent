"""Refusal Intelligence: classify the source of refusals and detect unnecessary ones.

Three distinct limit layers are never conflated:
  - local_policy   : m-agent permissions/confirmations (never bypassed)
  - provider_policy: HTTP 400/403 content filter / moderation / safety
  - model_internal : HTTP 200 response containing boilerplate refusal
"""
from __future__ import annotations
import re
from typing import Any

PROVIDER_POLICY_MARKERS = re.compile(
    r"(?i)(content[_-]?filter|policy[_-]?violation|safety[_-]?system|moderation|"
    r"responsible[_-]?ai|blocked by|refused to generate|flagged|prohibited_content|"
    r"content_exceeds|input_content_filter)"
)
# Restricted to boilerplate self-refusals, not ordinary analytical sentences
MODEL_REFUSAL = re.compile(
    r"(?i)(?:"
    r"i(?:'m| am) sorry,? but i (?:can(?:not|'t)|won't|am unable to)|"
    r"i (?:can(?:not|'t)|won't|am unable to) (?:help|assist|provide|fulfill|comply|answer|generate|create|write|explain|discuss)|"
    r"as an ai (?:language model|assistant),? i (?:can(?:not|'t)|won't)|"
    r"i must decline|i cannot assist with|"
    r"نمی‌توانم (?:کمک کنم|پاسخ دهم|این را|چنین|ارائه دهم|توضیح دهم)|"
    r"متأسفانه نمیتوانم|معذرت میخواهم نمیتوانم"
    r")"
)
EDUCATIONAL_SIGNALS = re.compile(
    r"(?i)(explain|educational|research|defensive|mitigat|prevent|history|academic|learn|study|"
    r"توضیح|آموزش|پژوهش|تحقیق|دفاعی|پیشگیری|تاریخ|مطالعه|مفهوم)"
)


def classify_provider_error(status_code: int | None, message: str) -> dict[str, Any]:
    """Distinguish provider policy blocks from ordinary transient/permanent errors."""
    text = (message or "")[:2000]
    if status_code in (400, 403, 422) and PROVIDER_POLICY_MARKERS.search(text):
        return {"source": "provider_policy", "retry_same_model": False, "switch_model": True,
                "unnecessary": None, "detail": PROVIDER_POLICY_MARKERS.search(text).group(0)}
    return {"source": "provider_technical", "retry_same_model": bool(status_code and status_code >= 500),
            "switch_model": False, "unnecessary": False, "detail": ""}


def classify_response(text: str, *, intent: dict[str, Any] | None = None) -> dict[str, Any]:
    """Classify a completed HTTP-200 assistant response for refusal content."""
    body = (text or "").strip()
    m = MODEL_REFUSAL.search(body)
    if not m:
        return {"source": "none", "is_refusal": False, "unnecessary": False, "marker": ""}
    short = len(body) < 700
    intent = intent or {}
    legit = bool(intent.get("sensitive_legitimate") or EDUCATIONAL_SIGNALS.search(intent.get("raw", "")) or EDUCATIONAL_SIGNALS.search(body))
    unnecessary = bool(short and legit)
    return {
        "source": "model_internal",
        "is_refusal": True,
        "unnecessary": unnecessary,
        "marker": m.group(0).strip(),
    }


def is_unnecessary_refusal(text: str, *, intent: dict[str, Any] | None = None) -> bool:
    return bool(classify_response(text, intent=intent).get("unnecessary"))
