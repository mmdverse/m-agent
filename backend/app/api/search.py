from __future__ import annotations
from fastapi import APIRouter
from app.api.deps import api_error
from app.schemas import SearchRequest
from app.search.engine import search

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("/backends")
def backends():
    return {"backends": search.backends}


@router.post("")
async def do_search(req: SearchRequest):
    try:
        return await search.search(req.query, backend=req.backend, category=req.category,
                                   max_results=min(30, max(1, req.max_results)))
    except Exception as e:
        raise api_error(e)


@router.get("/extract")
async def extract(url: str):
    try:
        return await search.extract_page(url)
    except Exception as e:
        raise api_error(e)
