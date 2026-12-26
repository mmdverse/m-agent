"""Isolated configuration loader (never writes outside magent-voice/)."""
from __future__ import annotations
import json, os
from pathlib import Path
from .models import CONFIG_DIR, ROOT

CONFIG_PATH = Path(os.environ.get("MAGENT_VOICE_CONFIG") or CONFIG_DIR / "default.json")
LEXICON_PATH = Path(os.environ.get("MAGENT_VOICE_LEXICON") or CONFIG_DIR / "lexicon.json")


def load_config(path: Path | None = None) -> dict:
    p = path or CONFIG_PATH
    with p.open(encoding="utf8") as f:
        return json.load(f)


def load_lexicon(path: Path | None = None) -> dict:
    p = path or LEXICON_PATH
    with p.open(encoding="utf8") as f:
        return json.load(f)


def save_config(cfg: dict, path: Path | None = None) -> None:
    p = path or CONFIG_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def save_lexicon(lex: dict, path: Path | None = None) -> None:
    p = path or LEXICON_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(lex, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
