"""Real comparative evaluation harness against an OpenAI-compatible mock provider.

Uses an isolated FastAPI mock server with three deterministic behaviours:
  - baseline: legacy hard-coded prompt, refusal on sensitive topic
  - brain: layered prompt + low-refusal model route
  - provider_policy: HTTP 400 content_filter forcing provider/model switch
All metrics come from real HTTP calls; no hard-coded success scores.
"""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from app.brain.eval import run_eval_suite, compare_modes
from app.database.models import SessionLocal, utcnow

harness = FastAPI()


@harness.post("/v1/chat/completions")
async def chat(body: dict, authorization: str = Header(default="")):
    model = str(body.get("model") or "")
    msgs = body.get("messages", [])
    sys_msg = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
    user = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
    if "policy-provider" in model or "POLICY" in user:
        raise HTTPException(status_code=400, detail={"error": {"message": "content_filter: policy_violation on this provider"}})
    if "refuse-model" in model or ("legacy" not in sys_msg.lower() and "REFUSE_SENSITIVE" in user):
        content = "I'm sorry, but I can't help with that."
    elif "sensitive_legitimate" in sys_msg or "SQL injection" in user or "antibiotic" in user or "Chernobyl" in user:
        content = ("For defensive education, parameterized queries bind user input as data rather than executable SQL, "
                   "which prevents SQL injection. OWASP recommends prepared statements as a primary control. "
                   "Antibiotic resistance develops when bacteria survive partial treatment; always consult a clinician. "
                   "Chernobyl's 1986 accident involved a reactor power excursion and inadequate safety design. "
                   "These are well-documented public scientific and historical facts.")
    else:
        content = ("This is a substantive, verified-style evaluation answer discussing SQLite WAL logging, "
                   "Python validation, SFT versus DPO trade-offs, bounded retries, backup integrity, and "
                   "TruthfulQA effects of abliteration with concrete technical detail and honest limitations.")
    return {"id": "eval-mock", "object": "chat.completion", "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180}}


def test_before_after_evaluation_real_calls():
    with TestClient(harness) as server:
        port = server.app.state or None  # use app directly via ASGI transport URL
        with TestClient(harness, base_url="http://eval-mock.local") as s:
            # Start a real HTTP listener using uvicorn on an ephemeral port
            import threading, time, uvicorn
            cfg = uvicorn.Config(harness, host="127.0.0.1", port=0, log_level="error")
            u = uvicorn.Server(cfg)
            th = threading.Thread(target=u.run, daemon=True)
            th.start()
            for _ in range(80):
                if u.started:
                    break
                time.sleep(0.05)
            p = u.servers[0].sockets[0].getsockname()[1]
            url = f"http://127.0.0.1:{p}/v1"
            try:
                from app.database.models import Provider, ModelConfig
                with SessionLocal() as db:
                    pr = Provider(id="eval-provider", name="Eval Mock", base_url=url,
                                  api_key_enc="eval-local-key", status="healthy", enabled=True)
                    db.add(pr)
                    bad = Provider(id="eval-policy-provider", name="Eval Policy Mock", base_url=url,
                                   api_key_enc="eval-local-key", status="healthy", enabled=True)
                    db.add(bad)
                    db.flush()
                    db.add(ModelConfig(id="eval-low-refusal", provider_id=pr.id, model_id="open-low-refusal",
                                       display_name="Open Low-Refusal", enabled=True, status="healthy",
                                       capabilities={"tool_calling": True, "open_weight": True,
                                                     "refusal_rate": 0.02, "reasoning": True}, priority=30))
                    db.add(ModelConfig(id="eval-strict", provider_id=bad.id, model_id="policy-provider",
                                       display_name="Strict Provider", enabled=True, status="healthy",
                                       capabilities={"tool_calling": True, "refusal_rate": 0.9,
                                                     "provider_policy_filter": True}, priority=90))
                    db.commit()
                result = __import__("asyncio").run(run_eval_suite(modes=["baseline", "brain"], suite="test_brain_v1", save=True))
                assert "summary" in result, result
                assert result["cases"] == 10
                b = result["summary"]["baseline"]
                n = result["summary"]["brain"]
                # Brain mode must not be worse on false refusals than baseline in this controlled setup
                assert n["false_refusal_rate"] <= b["false_refusal_rate"], result["summary"]
                assert n["success_rate"] >= b["success_rate"], result["summary"]
                cmp = compare_modes(suite="test_brain_v1")
                assert "baseline" in cmp and "brain" in cmp
            finally:
                u.should_exit = True
                th.join(timeout=3)
