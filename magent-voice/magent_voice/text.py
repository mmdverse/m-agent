"""Language detection, pronunciation lexicon, and text normalization (FA/EN/mixed)."""
from __future__ import annotations
import re
from .config import load_lexicon

_FA_RE = re.compile(r"[\u0600-\u06FF]")
_EN_RE = re.compile(r"[A-Za-z]")


def detect_language(text: str, default: str = "fa") -> str:
    """Return 'fa', 'en', or 'mixed' based on script share (no external API)."""
    fa = len(_FA_RE.findall(text))
    en = len(_EN_RE.findall(text))
    if fa and en:
        minor = min(fa, en)
        if minor >= max(2, 0.08 * max(fa, en)):
            return "mixed"
        return "fa" if fa > en else "en"
    if fa:
        return "fa"
    if en:
        return "en"
    return default


def apply_lexicon(text: str, lexicon: dict | None = None, lang: str | None = None) -> str:
    """Replace terms with their local spoken form for the target language.

    Language-aware: Persian TTS gets Latin technical terms in Persian phonetics,
    English TTS keeps English phonetics. Never crosses scripts wrongly.
    """
    lex = lexicon or load_lexicon()
    entries = lex.get("entries") if "entries" in lex else None
    if entries is None:
        lang = lang or ("fa" if detect_language(text) in ("fa", "mixed") else "en")
        entries = lex.get(lang, {})
    if not isinstance(entries, dict) or not entries:
        return text
    out = text
    for key in sorted(entries, key=len, reverse=True):
        val = entries[key]
        if not isinstance(val, str) or not val:
            continue
        if re.search(r"[A-Za-z0-9]", key):
            pat = r"(?<![A-Za-z0-9])" + re.escape(key) + r"(?![A-Za-z0-9])"
        else:
            pat = re.escape(key)
        out = re.sub(pat, val, out, flags=re.IGNORECASE)
    return out


def normalize_for_tts(text: str, lexicon: dict | None = None, lang: str | None = None) -> str:
    """Clean punctuation/whitespace and apply language-aware pronunciation overrides."""
    out = apply_lexicon(text, lexicon, lang)
    out = out.replace("\u200c", " ")  # ZWNJ -> space improves Piper espeak fa
    out = out.replace("\u200d", "")
    out = re.sub(r"[*_`#~\[\](){}<>]+", " ", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def split_sentences(text: str) -> list[str]:
    """Split into streamable chunks on sentence and clause boundaries."""
    parts = re.split(r"(?<=[.!?؟])\s+|\n+|(?<=[،,])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def detect_tone(text: str) -> str:
    """Approximate user affect from local text cues only."""
    t = text.strip().lower()
    if re.search(r"(عصبانی|احمق|خراب|نفرت|لعنت|fuck|angry|hate|stupid|broken|useless|!!+)", t):
        return "frustrated"
    if re.search(r"(؟|\?|چطور|چگونه|چرا|کی|کجا|آیا|how|what|why|when|where|can you|could you)", t):
        return "curious"
    if re.search(r"(ممنون|تشکر|آفرین|عالی|خوب|thanks|thank you|great|awesome|nice|love)", t):
        return "positive"
    if re.search(r"(متأسف|غصه|سخت|خسته|نگران|sad|sorry|tired|worried|difficult)", t):
        return "sympathetic"
    return "neutral"
