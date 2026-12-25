"""Independent Internet Gateway API: multi-path search, extraction, citations, self-test."""
from __future__ import annotations
from typing import Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api.deps import api_error
from app.internet import internet_gateway as gateway
from app.internet import sources as source_store
from app.internet.searxng import searxng

router = APIRouter(prefix="/api/internet", tags=["internet"])


class SearchReq(BaseModel):
    query: str
    backend: str = "auto"
    category: str = "general"
    max_results: int = 10
    parallel: bool = False
    run_id: str | None = None
    project_id: str | None = None


class ExtractReq(BaseModel):
    url: str
    max_chars: int = 30000
    run_id: str | None = None


class VerifyReq(BaseModel):
    source_id: str


@router.get("/status")
async def status():
    return await gateway.status()


@router.post("/selftest")
async def selftest():
    return await gateway.self_test()


@router.post("/search")
async def search(req: SearchReq):
    try:
        return await gateway.search(req.query, backend=req.backend, category=req.category,
                                    max_results=min(max(req.max_results, 1), 30),
                                    parallel=req.parallel, run_id=req.run_id,
                                    project_id=req.project_id)
    except Exception as e:
        raise api_error(e)


@router.post("/extract")
async def extract(req: ExtractReq):
    try:
        return await gateway.extract(req.url, max_chars=min(max(req.max_chars, 100), 100000),
                                     run_id=req.run_id)
    except Exception as e:
        raise api_error(e)


@router.get("/sources")
def sources(limit: int = 50, query: str = "", run_id: str | None = None):
    return {"sources": source_store.list_sources(limit=limit, query=query, run_id=run_id)}


@router.get("/sources/{source_id}")
def source_detail(source_id: str):
    item = source_store.get_source(source_id)
    if not item:
        raise HTTPException(status_code=404, detail="Source not found")
    return item


@router.post("/sources/verify")
async def verify_source(req: VerifyReq):
    try:
        return await gateway.verify_source(req.source_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Source not found")
    except Exception as e:
        raise api_error(e)


@router.get("/searxng/status")
async def searxng_status():
    return await searxng.status()


@router.post("/searxng/start")
async def searxng_start():
    ok = await searxng.ensure_running()
    return {"started": ok, **(await searxng.status())}


@router.post("/searxng/stop")
async def searxng_stop():
    return {"stopped": searxng.stop()}
