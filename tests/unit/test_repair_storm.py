"""Repair-storm stopper contract (plan V2 C-2).

Plain rule: a failure class that already had its repair attempt, and produced the
SAME class again, must not spawn another repair step. A DIFFERENT class means
real progress and earns one more attempt — with a hard cap of two repairs per
original step. Also: the repair channel must check the provider ledger and sink
quota-exhausted providers to the end of its candidate order.
"""
from __future__ import annotations

from app.agent.repair_policy import decide, MAX_REPAIRS_PER_ORIGIN
from app.nextgen import repair_model


def test_first_failure_of_an_ordinary_step_allows_a_repair():
    lineage: dict = {}
    d = decide(lineage, "step-abc", "syntax_error")
    assert d["insert"] is True and d["reason"] == "first_failure"
    assert lineage == {}  # registration happens only when the repair step is created
    assert d["new_entry"] == {"origin": "step-abc", "kinds": ["syntax_error"]}


def test_same_failure_class_never_repeats():
    lineage = {"repair-abc-0": {"origin": "step-abc", "kinds": ["syntax_error"]}}
    d = decide(lineage, "repair-abc-0", "syntax_error")
    assert d["insert"] is False
    assert "same failure class" in d["reason"]
    assert d["new_entry"] is None


def test_different_failure_class_earns_one_more_attempt():
    lineage = {"repair-abc-0": {"origin": "step-abc", "kinds": ["syntax_error"]}}
    d = decide(lineage, "repair-abc-0", "network")
    assert d["insert"] is True
    assert d["new_entry"] == {"origin": "step-abc", "kinds": ["syntax_error", "network"]}


def test_hard_cap_after_two_repairs():
    lineage = {"repair-abc-0": {"origin": "step-abc", "kinds": ["syntax_error", "network"]}}
    d = decide(lineage, "repair-abc-0", "permission")  # even a NEW class is refused
    assert d["insert"] is False
    assert "already went through 2" in d["reason"]
    assert MAX_REPAIRS_PER_ORIGIN == 2


def test_repair_chain_of_the_observed_storm_is_cut_at_first_repeat():
    # The real-world storm: "Repair after unknown: Repair after unknown: ..." —
    # the first repair failed with the SAME unknown class. Second knock = refused.
    lineage: dict = {}
    d1 = decide(lineage, "step-x", "unknown")
    assert d1["insert"] is True
    lineage["repair-x-0"] = d1["new_entry"]
    d2 = decide(lineage, "repair-x-0", "unknown")
    assert d2["insert"] is False


def test_repair_channel_sinks_ledger_limited_providers_to_the_end(monkeypatch):
    """C-2 + قطعه ۲: the repair channel checks the ledger BEFORE knocking."""
    from app.core import config as _cfg
    from app.database.models import ModelConfig, Provider, SessionLocal
    from app.core.security import obfuscate_key
    from app.providers import limits

    def _prov(name, prio):
        with SessionLocal() as db:
            p = Provider(id=f"storm-{name}", name=f"Storm {name}",
                         base_url=f"http://127.0.0.1:1/{name}",
                         api_key_enc=obfuscate_key("sk-x"), enabled=True)
            db.add(p)
            db.flush()
            db.add(ModelConfig(id=f"storm-m-{name}", provider_id=p.id, model_id="mx",
                               display_name=name, enabled=True, priority=prio,
                               capabilities={}))
            db.commit()
            return p.id

    _add = {}
    _add["A"] = _prov("A", 90)   # top priority
    _add["B"] = _prov("B", 50)
    try:
        limits.mark_limited(_add["A"], "HTTP 429: quota exhausted (test)")
        ch = repair_model.RepairChannel(str(_cfg.DB_PATH), timeout=5)
        cands = ch.candidates()
        ids = [c.get("provider_id") for c in cands]
        assert _add["A"] in ids and _add["B"] in ids
        assert ids.index(_add["B"]) < ids.index(_add["A"]), \
            "quota-limited provider must be tried last, not first"
    finally:
        limits.clear(_add["A"])
        with SessionLocal() as db:
            db.query(ModelConfig).filter(ModelConfig.id.like("storm-m-%")).delete(synchronize_session=False)
            db.query(Provider).filter(Provider.id.like("storm-%")).delete(synchronize_session=False)
            db.commit()
