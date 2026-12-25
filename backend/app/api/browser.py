from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.api.deps import api_error
from app.browser.adapter import browser
from app.schemas import BrowserActionRequest, BrowserNavigateRequest

router = APIRouter(prefix="/api/browser", tags=["browser"])


@router.get("/capabilities")
async def capabilities():
    return await browser.probe_playwright()


@router.get("/tabs")
def tabs():
    return {"tabs": browser.tabs(), "mode": browser.capabilities()["mode"]}


@router.post("/tabs")
def new_tab():
    return {"tab": browser.new_tab().snapshot()}


@router.delete("/tabs/{tab_id}")
def close_tab(tab_id: str):
    return {"closed": browser.close_tab(tab_id)}


@router.post("/navigate")
async def navigate(req: BrowserNavigateRequest):
    try:
        return await browser.navigate(req.url, tab_id=req.tab_id)
    except Exception as e:
        raise api_error(e)


@router.post("/back")
async def back(tab_id: str | None = None):
    try:
        return await browser.back(tab_id)
    except Exception as e:
        raise api_error(e)


@router.post("/forward")
async def forward(tab_id: str | None = None):
    try:
        return await browser.forward(tab_id)
    except Exception as e:
        raise api_error(e)


class BrowserAction(BaseModel):
    fields: dict = {}
    files: dict[str, list[str]] = {}

    action: str
    tab_id: str | None = None
    selector: str = ""
    text: str = ""
    direction: str = "down"
    url: str = ""
    dest: str = "uploads/download"
    path: str = ""
    method: str = "POST"


@router.get("/performance")
async def performance(url: str):
    try:
        return await browser.performance_metrics(url)
    except Exception as e:
        raise api_error(e)


@router.post("/action")
async def action(req: BrowserAction):
    try:
        a = req.action
        if a == "click":
            return await browser.click(req.selector, tab_id=req.tab_id)
        if a == "type":
            return await browser.type_text(req.selector, req.text, tab_id=req.tab_id)
        if a == "fill_form":
            return await browser.fill_form(req.selector, req.fields, req.method, req.tab_id)
        if a == "scroll":
            return await browser.scroll(req.direction, tab_id=req.tab_id)
        if a == "screenshot":
            return await browser.screenshot(req.path, tab_id=req.tab_id)
        if a == "download":
            return await browser.download(req.url, req.dest)
        if a == "submit_form":
            return await browser.submit_form(req.selector, req.fields, method=req.method, tab_id=req.tab_id)
        if a == "performance":
            return await browser.performance_metrics(req.url)
        if a == "inspect":
            return browser._tab(req.tab_id).snapshot()
        raise ValueError(f"Unknown browser action: {a}")
    except Exception as e:
        raise api_error(e)
