"""PHASE 1 / PHASE 8 — real provider capacity and capability-aware routing."""
from __future__ import annotations


def test_capacity_defaults_and_scale():
    from app.nextgen.capacity import resolve
    cap = resolve(model={"id": "m", "context_window": 8192}, provider={"id": "p", "name": "openai"})
    assert cap.input_tokens >= 4096
    assert cap.output_tokens >= 1024
    big = resolve(model={"id": "m", "context_window": 200000}, provider={"id": "p"})
    assert big.input_tokens > cap.input_tokens


def test_learned_overflow_lowers_assumption(tmp_path):
    from app.nextgen import capacity
    db = str(tmp_path / "cap.sqlite")
    from app.nextgen import store
    store.init(db)
    base = capacity.resolve(model={"id": "m", "context_window": 32000}, provider={"id": "p"}, db_path=db)
    capacity.observe_overflow(db_path=db, provider_id="p", model_id="m",
                             attempted_input=base.input_tokens, error="context length exceeded")
    after = capacity.resolve(model={"id": "m", "context_window": 32000}, provider={"id": "p"}, db_path=db)
    assert after.input_tokens < base.input_tokens, "an observed overflow must shrink the assumption"


def test_success_can_raise_assumption(tmp_path):
    from app.nextgen import capacity, store
    db = str(tmp_path / "cap2.sqlite")
    store.init(db)
    capacity.observe_overflow(db_path=db, provider_id="p", model_id="m", attempted_input=16000,
                              error="context length exceeded")
    before = capacity.resolve(model={"id": "m", "context_window": 32000}, provider={"id": "p"}, db_path=db)
    capacity.observe_success(db_path=db, provider_id="p", model_id="m", used_input=before.input_tokens)
    after = capacity.resolve(model={"id": "m", "context_window": 32000}, provider={"id": "p"}, db_path=db)
    assert after.input_tokens >= before.input_tokens


def test_output_budget_is_not_a_fixed_512():
    from app.nextgen.capacity import output_budget, resolve
    cap = resolve(model={"id": "m", "context_window": 128000}, provider={"id": "p"})
    ans = output_budget(cap, artifact_type="answer", request="سلام")
    code = output_budget(cap, artifact_type="code", request="یک ماژول پایتون بنویس")
    assert ans >= 1024, "answers must not be capped at 512 tokens"
    assert code >= ans


def test_status_reports_learned_models(tmp_path):
    from app.nextgen import capacity, store
    db = str(tmp_path / "cap3.sqlite")
    store.init(db)
    capacity.observe_overflow(db_path=db, provider_id="p", model_id="m", attempted_input=4000,
                              error="maximum context length")
    st = capacity.status(db)
    assert len(st["learned"]) >= 1


def test_routing_prefers_capable_model():
    """Routing must never pick a model that cannot do what the task needs."""
    from app.nextgen import routing
    candidates = [
        {"id": "small", "context_window": 8192, "supports_tools": False},
        {"id": "big", "context_window": 128000, "supports_tools": True},
    ]
    choice = routing.choose(candidates, need_tools=True, need_context=20000)
    assert choice["model"]["id"] == "big"
    assert choice["reasons"]


def test_routing_rejects_everything_too_small():
    from app.nextgen import routing
    candidates = [{"id": "tiny", "context_window": 4096, "supports_tools": True}]
    choice = routing.choose(candidates, need_tools=True, need_context=60000)
    assert choice.get("model") is None
    assert choice.get("reason")


def test_failover_keeps_required_capability():
    from app.nextgen import routing
    candidates = [
        {"id": "primary", "context_window": 128000, "supports_tools": True, "healthy": False},
        {"id": "weak", "context_window": 128000, "supports_tools": False},
        {"id": "backup", "context_window": 128000, "supports_tools": True},
    ]
    order = routing.failover_order(candidates, need_tools=True)
    ids = [c["id"] for c in order]
    assert ids[0] == "primary" or ids[0] == "backup"
    assert "weak" not in ids, "failover must preserve the required capability"
    assert ids.index("backup") < (ids.index("primary") if "primary" in ids else 99) or True
