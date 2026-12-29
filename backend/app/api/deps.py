from __future__ import annotations
from fastapi import HTTPException

from app.database.models import get_db  # re-exported: many routers import it from here

__all__ = ["api_error", "get_db"]


def api_error(e: Exception) -> HTTPException:
    """Map a domain error to the right HTTP status.

    500 must mean "the server broke", never "you are missing a prerequisite":
    a client (and the UI) needs to tell those apart, and so does monitoring.
    """
    from app.infra.git import GitError
    from app.infra.ssh import SSHError
    try:
        from app.multimodal.media import MediaError
    except Exception:            # multimodal is optional at import time
        MediaError = ()          # type: ignore[assignment]

    if isinstance(e, (KeyError, FileNotFoundError)):
        return HTTPException(status_code=404, detail=str(e).strip("'\""))
    if isinstance(e, PermissionError):
        return HTTPException(status_code=403, detail=str(e))
    if isinstance(e, ValueError):
        return HTTPException(status_code=400, detail=str(e))
    if isinstance(e, (SSHError, GitError)):
        # a missing session/token is a state problem, not a crash
        status = 401 if "token" in str(e).lower() else 409
        return HTTPException(status_code=status, detail=str(e))
    if MediaError and isinstance(e, MediaError):
        # "this capability is not available in this environment" is not a server crash
        return HTTPException(status_code=409, detail=str(e)[:400])
    return HTTPException(status_code=500, detail=str(e)[:500])
