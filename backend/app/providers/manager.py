"""Provider & Model manager — four-field setup, one provider -> many models, backend-only keys."""
from __future__ import annotations
import uuid
from typing import Any
from sqlalchemy.orm import Session

from app.core.config import redact_secrets
from app.core.security import validate_base_url, obfuscate_key, deobfuscate_key, mask_key, key_fingerprint
from app.database.models import Provider, ModelConfig, UsageStat
from app.providers.client import OpenAICompatibleClient, ProviderError
from app.providers.agentrouter import AgentRouterClient, is_agentrouter
from app.schemas import ProviderCreate, ProviderUpdate, ModelCreate, ModelUpdate


def _uid() -> str:
    return uuid.uuid4().hex[:16]


def _default_advanced() -> dict:
    return {
        "context_length": 200000, "max_output_tokens": 65536, "temperature": 0.7,
        "timeout": 0, "retry_count": 1, "priority": 50, "custom_headers": {},  # 0 = unlimited
        "custom_api_path": "", "compatibility": {},
    }


def _provider_timeout(adv: dict) -> int | None:
    t = adv.get("timeout", 0)
    return int(t) if t and int(t) > 0 else None


def get_client(db: Session, provider: Provider) -> OpenAICompatibleClient:
    adv = _default_advanced() | (provider.advanced or {})
    # IMPORTANT (audit F2/P1): never rewrite a provider's real window. A local 8k
    # model must stay 8k, otherwise compaction never runs and every request
    # overflows. Capacity resolution lives in app.nextgen.capacity and treats the
    # stored value as authoritative.
    key = deobfuscate_key(provider.api_key_enc)
    if is_agentrouter(provider.name, provider.base_url):
        client = AgentRouterClient(provider.base_url, key, advanced=adv,
                                   timeout=_provider_timeout(adv))
    else:
        client = OpenAICompatibleClient(provider.base_url, key, advanced=adv,
                                        timeout=_provider_timeout(adv))
    client.provider_id = provider.id
    return client


def serialize_provider(db: Session, p: Provider) -> dict:
    key = deobfuscate_key(p.api_key_enc)
    models = [serialize_model(m) for m in p.models]
    default = next((m for m in models if m.get("is_default")), models[0] if models else None)
    return {
        "id": p.id, "name": p.name, "base_url": p.base_url,
        "api_key_masked": mask_key(key) if key else "None",
        "has_api_key": bool(key), "key_fingerprint": key_fingerprint(key) if key else "",
        "advanced": _default_advanced() | (p.advanced or {}),
        "status": p.status, "last_error": p.last_error, "last_tested_at": p.last_tested_at,
        "enabled": p.enabled, "model_count": len(models), "models": models,
        "default_model": default, "created_at": p.created_at, "updated_at": p.updated_at,
    }


def serialize_model(m: ModelConfig) -> dict:
    return {
        "id": m.id, "provider_id": m.provider_id, "model_id": m.model_id,
        "display_name": m.display_name or m.model_id, "enabled": m.enabled,
        "is_default": m.is_default, "capabilities": m.capabilities or {},
        "latency_ms": m.latency_ms, "status": m.status, "last_error": m.last_error,
        "priority": m.priority, "system_prompt": m.system_prompt or "", "created_at": m.created_at,
    }


def list_providers(db: Session) -> list[dict]:
    return [serialize_provider(db, p) for p in db.query(Provider).order_by(Provider.created_at).all()]


def get_provider(db: Session, provider_id: str) -> Provider | None:
    return db.get(Provider, provider_id)


def get_model(db: Session, model_id: str) -> ModelConfig | None:
    """Lookup by internal model row id or by provider-qualified 'provider_id::model_id'."""
    if "::" in model_id:
        pid, mid = model_id.split("::", 1)
        return db.query(ModelConfig).filter_by(provider_id=pid, model_id=mid).first()
    return db.get(ModelConfig, model_id)


def _ensure_single_default(db: Session, model: ModelConfig) -> None:
    for other in db.query(ModelConfig).filter(ModelConfig.id != model.id, ModelConfig.is_default.is_(True)).all():
        other.is_default = False
    model.is_default = True


def create_provider(db: Session, data: ProviderCreate) -> dict:
    if db.query(Provider).filter_by(name=data.name.strip()).first():
        raise ValueError(f"Provider '{data.name}' already exists")
    url = validate_base_url(data.base_url)
    prov = Provider(
        id=_uid(), name=data.name.strip(), base_url=url,
        api_key_enc=obfuscate_key(data.api_key.strip()),
        advanced=_default_advanced() | (data.advanced or {}),
    )
    db.add(prov)
    db.flush()
    model = ModelConfig(
        id=_uid(), provider_id=prov.id, model_id=data.model_id.strip(),
        display_name=(data.display_name or data.model_id).strip(), is_default=True,
    )
    db.add(model)
    db.commit()
    db.refresh(prov)
    return serialize_provider(db, prov)


def update_provider(db: Session, provider_id: str, data: ProviderUpdate) -> dict:
    p = get_provider(db, provider_id)
    if not p:
        raise KeyError("Provider not found")
    if data.name is not None:
        clash = db.query(Provider).filter(Provider.name == data.name.strip(), Provider.id != p.id).first()
        if clash:
            raise ValueError("Provider name already in use")
        p.name = data.name.strip()
    if data.base_url is not None:
        p.base_url = validate_base_url(data.base_url)
        p.status = "untested"
    if data.api_key is not None:  # replace without exposing stored value
        p.api_key_enc = obfuscate_key(data.api_key.strip())
        p.status = "untested"
    if data.enabled is not None:
        p.enabled = data.enabled
        if not data.enabled:
            p.status = "disabled"
    if data.advanced:
        p.advanced = _default_advanced() | (p.advanced or {}) | data.advanced
    db.commit()
    db.refresh(p)
    return serialize_provider(db, p)


def delete_provider(db: Session, provider_id: str) -> bool:
    p = get_provider(db, provider_id)
    if not p:
        return False
    db.delete(p)
    db.commit()
    return True


def add_model(db: Session, provider_id: str, data: ModelCreate) -> dict:
    p = get_provider(db, provider_id)
    if not p:
        raise KeyError("Provider not found")
    if db.query(ModelConfig).filter_by(provider_id=provider_id, model_id=data.model_id.strip()).first():
        raise ValueError("This Model ID already exists under the provider")
    existing_models = db.query(ModelConfig).filter_by(provider_id=provider_id).count()
    m = ModelConfig(
        id=_uid(), provider_id=provider_id, model_id=data.model_id.strip(),
        display_name=(data.display_name or data.model_id).strip(),
        capabilities=data.capabilities, priority=data.priority,
        system_prompt=(data.system_prompt or "")[:8000],
        is_default=existing_models == 0,
    )
    db.add(m)
    if existing_models == 0:
        _ensure_single_default(db, m)
    db.commit()
    db.refresh(m)
    return serialize_model(m)


def update_model(db: Session, model_id: str, data: ModelUpdate) -> dict:
    m = get_model(db, model_id)
    if not m:
        raise KeyError("Model not found")
    for field in ("display_name", "enabled", "capabilities", "priority", "system_prompt"):
        val = getattr(data, field)
        if val is not None:
            setattr(m, field, val)
    if data.is_default:
        _ensure_single_default(db, m)
    db.commit()
    db.refresh(m)
    return serialize_model(m)


def delete_model(db: Session, model_id: str) -> bool:
    m = get_model(db, model_id)
    if not m:
        return False
    provider_id = m.provider_id
    was_default = m.is_default
    db.delete(m)
    db.flush()
    if was_default:
        nxt = db.query(ModelConfig).filter_by(provider_id=provider_id).first()
        if nxt:
            _ensure_single_default(db, nxt)
    db.commit()
    return True


async def test_model(db: Session, model_id: str) -> dict:
    m = get_model(db, model_id)
    if not m:
        raise KeyError("Model not found")
    p = get_provider(db, m.provider_id)
    if not p:
        raise KeyError("Provider not found")
    client = get_client(db, p)
    result = await client.test_connection(m.model_id)
    m.status = "healthy" if result["healthy"] else "error"
    m.last_error = result["error"]
    m.latency_ms = result["latency_ms"]
    p.status = m.status
    p.last_error = result["error"]
    p.last_tested_at = __import__("app.database.models", fromlist=["utcnow"]).utcnow()
    db.add(UsageStat(provider_id=p.id, model_id=m.id, latency_ms=result["latency_ms"],
                     success=result["healthy"], tokens_in=0, tokens_out=0))
    db.commit()
    return {"provider_id": p.id, "model_id": m.id, "model": serialize_model(m), **result}


async def test_provider(db: Session, provider_id: str, model_id: str | None = None) -> dict:
    p = get_provider(db, provider_id)
    if not p:
        raise KeyError("Provider not found")
    m = get_model(db, model_id) if model_id else (
        next((x for x in p.models if x.is_default), p.models[0] if p.models else None))
    if not m or m.provider_id != p.id:
        return {"healthy": False, "error": "No model configured for this provider", "provider_id": p.id}
    return await test_model(db, m.id)


async def fetch_models(db: Session, provider_id: str) -> dict:
    p = get_provider(db, provider_id)
    if not p:
        raise KeyError("Provider not found")
    supported, ids, error = await get_client(db, p).list_models()
    existing = {m.model_id for m in p.models}
    return {"supported": supported, "models": ids, "existing": sorted(existing),
            "new_models": [i for i in ids if i not in existing], "error": error}


def record_usage(db: Session, provider_id: str | None, model_id: str | None,
                 usage: dict, latency_ms: float, success: bool) -> None:
    try:
        u = usage or {}
        db.add(UsageStat(provider_id=provider_id, model_id=model_id,
                         tokens_in=int(u.get("prompt_tokens") or 0),
                         tokens_out=int(u.get("completion_tokens") or 0),
                         latency_ms=round(latency_ms, 1), success=success))
        db.commit()
    except Exception:
        db.rollback()
