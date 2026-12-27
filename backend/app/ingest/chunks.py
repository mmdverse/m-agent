"""Lossless, order-preserving line chunker for arbitrarily large inputs."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable

DEFAULT_CHUNK_LINES = 180
DEFAULT_CHUNK_CHARS = 10000
MIN_CHUNK_LINES = 1


@dataclass
class Chunk:
    index: int
    start_line: int          # 1-based inclusive
    end_line: int            # 1-based inclusive
    start_char: int          # absolute char offset in source
    end_char: int            # exclusive
    text: str
    sha256: str
    status: str = "pending"  # pending | processing | done | failed

    @property
    def line_count(self) -> int:
        return self.end_line - self.start_line + 1

    def to_dict(self) -> dict:
        return {"index": self.index, "start_line": self.start_line,
                "end_line": self.end_line, "start_char": self.start_char,
                "end_char": self.end_char, "sha256": self.sha256,
                "status": self.status, "text": self.text}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_to_lines(text: str) -> list[str]:
    """Split keeping exact line boundaries (no line lost, no newline invented)."""
    if not text:
        return []
    parts = text.splitlines(keepends=True)
    if parts and text.endswith(("\n", "\r")):
        return parts
    # splitlines(keepends=True) returns final unterminated line as-is.
    return parts


def chunk_text(
    text: str,
    *,
    chunk_lines: int = DEFAULT_CHUNK_LINES,
    chunk_chars: int = DEFAULT_CHUNK_CHARS,
) -> list[Chunk]:
    """Partition text into ordered, contiguous, non-overlapping chunks.

    Guarantees:
      * every line appears in exactly one chunk (1..N), Persian/English/mixed preserved
      * concatenating chunk.text reproduces the original text byte-for-byte
      * chunk limits adapt down for very long single lines (never truncate a line)
    """
    raw = str(text or "")
    if not raw:
        return []
    lines = split_to_lines(raw)
    max_lines = max(MIN_CHUNK_LINES, int(chunk_lines))
    max_chars = max(256, int(chunk_chars))
    chunks: list[Chunk] = []
    cur: list[str] = []
    cur_start_line = 1
    cur_start_char = 0
    char_pos = 0
    for idx, line in enumerate(lines, start=1):
        line_len = len(line)
        # A single huge line gets its own chunk rather than being cut mid-line.
        if cur and ((len(cur) >= max_lines) or
                    (sum(len(x) for x in cur) + line_len > max_chars)):
            body = "".join(cur)
            chunks.append(Chunk(
                index=len(chunks), start_line=cur_start_line, end_line=idx - 1,
                start_char=cur_start_char, end_char=char_pos, text=body,
                sha256=sha256_text(body)))
            cur = []
            cur_start_line = idx
            cur_start_char = char_pos
        cur.append(line)
        char_pos += line_len
    if cur:
        body = "".join(cur)
        chunks.append(Chunk(
            index=len(chunks), start_line=cur_start_line, end_line=len(lines),
            start_char=cur_start_char, end_char=char_pos, text=body,
            sha256=sha256_text(body)))
    assert "".join(c.text for c in chunks) == raw, "chunker lost or duplicated content"
    return chunks


def verify_coverage(chunks: Iterable[Chunk], total_lines: int) -> dict:
    """Return exact coverage report; no silent gaps or duplicates allowed."""
    cs = list(chunks)
    seen: list[int] = []
    for c in cs:
        sl = c["start_line"] if isinstance(c, dict) else c.start_line
        el = c["end_line"] if isinstance(c, dict) else c.end_line
        seen.extend(range(sl, el + 1))
    expected = list(range(1, total_lines + 1))
    missing = sorted(set(expected) - set(seen))
    duplicates = sorted({n for n in seen if seen.count(n) > 1})[:50]
    def _sl(c): return c["start_line"] if isinstance(c, dict) else c.start_line
    def _el(c): return c["end_line"] if isinstance(c, dict) else c.end_line
    ordered = all(_el(cs[i]) + 1 == _sl(cs[i + 1]) for i in range(len(cs) - 1)) and \
        (not cs or _sl(cs[0]) == 1) and (not cs or _el(cs[-1]) == total_lines)
    return {
        "total_lines": total_lines,
        "chunk_count": len(cs),
        "covered_lines": len(set(seen) & set(expected)),
        "complete": not missing and not duplicates and ordered,
        "contiguous": ordered,
        "missing_lines": missing[:100],
        "duplicate_lines": duplicates,
    }


def line_range(text: str, start_line: int, end_line: int | None = None) -> str:
    """Extract exact 1-based inclusive line range from original text."""
    lines = split_to_lines(text)
    if not lines:
        return ""
    s = max(1, int(start_line))
    e = len(lines) if end_line is None else min(len(lines), int(end_line))
    if e < s:
        return ""
    return "".join(lines[s - 1:e])
