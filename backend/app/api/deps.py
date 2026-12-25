from __future__ import annotations
from fastapi import HTTPException
from app.database.models import get_db


def api_error(e: Exception) -> HTTPException:
    if isinstance(e, (KeyError, FileNotFoundError)):
        return HTTPException(status_code=404, detail=str(e))
    if isinstance(e, PermissionError):
        return HTTPException(status_code=403, detail=str(e))
    if isinstance(e, ValueError):
        return HTTPException(status_code=400, detail=str(e))
    return HTTPException(status_code=500, detail=str(e)[:500])
