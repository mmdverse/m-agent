from __future__ import annotations
import json
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.api.deps import get_db
from app.core import config
from app.core.security import get_permissions
from app.database.models import Setting, utcnow
from app.schemas import SettingsUpdate

router = APIRouter(prefix="/api/settings", tags=["settings"])

DEFAULTS = {
    "language": "fa", "theme": "system", "default_workspace": "workspace/",
    "default_model": None, "fallback_model": None, "auto_routing": True,
    "autonomy": "FULL", "browser_backend": "auto", "searxng_url": config.SEARXNG_URL,
    "search_backends": ["ddgs", "searxng", "html"], "skill_auto_loading": True,
    "memory_retention_days": 365, "port": config.PORT, "host": config.HOST,
    "log_level": config.LOG_LEVEL, "max_concurrency": config.MAX_CONCURRENCY,
}


def get_settings(db: Session) -> dict:
    out = dict(DEFAULTS)
    for s in db.query(Setting).all():
        out[s.key] = s.value.get("value") if isinstance(s.value, dict) and "value" in s.value else s.value
    out["permissions"] = get_permissions()
    return out


@router.get("")
def read_settings(db: Session = Depends(get_db)):
    return get_settings(db)


@router.put("")
def write_settings(req: SettingsUpdate, db: Session = Depends(get_db)):
    for k, v in req.values.items():
        rec = db.get(Setting, k)
        if not rec:
            rec = Setting(key=k)
            db.add(rec)
        rec.value = {"value": v}
        rec.updated_at = utcnow()
    db.commit()
    return get_settings(db)
