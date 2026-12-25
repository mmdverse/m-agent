from __future__ import annotations
from fastapi import APIRouter, Depends
from app.api.deps import api_error, get_db
from app.providers import manager
from app.schemas import ModelCreate, ModelUpdate, ProviderCreate, ProviderUpdate
from sqlalchemy.orm import Session

router = APIRouter(prefix="/api", tags=["providers"])


@router.get("/providers")
def list_providers(db: Session = Depends(get_db)):
    return {"providers": manager.list_providers(db)}


@router.post("/providers")
def create_provider(req: ProviderCreate, db: Session = Depends(get_db)):
    try:
        return manager.create_provider(db, req)
    except Exception as e:
        raise api_error(e)


@router.get("/providers/{provider_id}")
def get_provider(provider_id: str, db: Session = Depends(get_db)):
    p = manager.get_provider(db, provider_id)
    if not p:
        raise api_error(KeyError("Provider not found"))
    return manager.serialize_provider(db, p)


@router.patch("/providers/{provider_id}")
def update_provider(provider_id: str, req: ProviderUpdate, db: Session = Depends(get_db)):
    try:
        return manager.update_provider(db, provider_id, req)
    except Exception as e:
        raise api_error(e)


@router.delete("/providers/{provider_id}")
def delete_provider(provider_id: str, db: Session = Depends(get_db)):
    return {"deleted": manager.delete_provider(db, provider_id)}


@router.post("/providers/{provider_id}/test")
async def test_provider(provider_id: str, model_id: str | None = None, db: Session = Depends(get_db)):
    try:
        return await manager.test_provider(db, provider_id, model_id)
    except Exception as e:
        raise api_error(e)


@router.post("/providers/{provider_id}/fetch-models")
async def fetch_models(provider_id: str, db: Session = Depends(get_db)):
    try:
        return await manager.fetch_models(db, provider_id)
    except Exception as e:
        raise api_error(e)


@router.post("/providers/{provider_id}/models")
def add_model(provider_id: str, req: ModelCreate, db: Session = Depends(get_db)):
    try:
        return manager.add_model(db, provider_id, req)
    except Exception as e:
        raise api_error(e)


@router.get("/models")
def list_models(db: Session = Depends(get_db)):
    from app.database.models import ModelConfig
    return {"models": [manager.serialize_model(m) for m in db.query(ModelConfig).all()]}


@router.patch("/models/{model_id}")
def update_model(model_id: str, req: ModelUpdate, db: Session = Depends(get_db)):
    try:
        return manager.update_model(db, model_id, req)
    except Exception as e:
        raise api_error(e)


@router.delete("/models/{model_id}")
def delete_model(model_id: str, db: Session = Depends(get_db)):
    return {"deleted": manager.delete_model(db, model_id)}


@router.post("/models/{model_id}/test")
async def test_model(model_id: str, db: Session = Depends(get_db)):
    try:
        return await manager.test_model(db, model_id)
    except Exception as e:
        raise api_error(e)
