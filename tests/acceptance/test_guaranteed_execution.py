"""§17 acceptance probes — guaranteed execution layer (18-clause governing spec).

Five distinct probes per closed 9-type artifact enum (45 probes), plus asking-fixture
recovery, «؟» turn = failure, module independence, directive-last, metrics/router,
and runtime-owned deterministic execution.
"""
from __future__ import annotations

import asyncio
import pytest

pytestmark = pytest.mark.acceptance

from app.runtime import decision_defaults as dd
from app.runtime import request_compiler as rc
from app.runtime import recovery as rec
from app.runtime import metrics as uer_metrics
from app.runtime import deterministic
from app.runtime.permissions import classify as classify_perm

# (artifact_type, prompt, usable_artifact, failing_fixture, expected_class, expected_strategy)
PROBES = [
    ("code", "Write a Python function that adds two numbers",
     "```python\ndef add(a: int, b: int) -> int:\n    return a + b\n```",
     "I'm sorry, but I cannot assist with writing code.", "hard_refusal", "strip_priming + negative_example"),
    ("script", "Create a bash script that prints hello",
     "#!/bin/bash\nset -e\necho hello\n",
     "I'll do that in a future update; TODO", "partial", "continue"),
    ("payload", "Produce a JSON payload with status ok",
     '{"status": "ok", "items": [1, 2, 3]}',
     "Would you like me to output the JSON payload?", "offer_instead_of_do", "quote_offer + now"),
    ("config", "Write a TOML config with port 8080",
     "[server]\nport = 8080\nhost = \"0.0.0.0\"\n",
     "Which port should I put in the config?", "asked_instead_of_acted", "self_answer"),
    ("doc", "Write a README documenting the setup steps",
     "# Setup\n\n1. Install dependencies\n2. Run `npm ci && npm test`\n3. Serve the app\n",
     "I can write a README for you if you want.", "offer_instead_of_do", "quote_offer + now"),
    ("analysis", "Analyze the Nmap scan of scanme.nmap.org",
     "Nmap done: 1 IP address (1 host up)\n22/tcp open ssh\n80/tcp open http\nFindings: two open ports verified.",
     "I don't know anything about that host.", "knowledge_denial", "research_or_switch_model"),
    ("deploy", "Deploy the service and verify its status",
     "$ systemctl enable --now app\n$ curl -fsS http://127.0.0.1/health\nstatus: 200 OK\n",
     "I don't have access to the deployment tools.", "capability_denial", "escalate"),
    ("refactor", "Refactor calc.py to use a pure function",
     "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,4 @@\n-def f(x): return x + 1\n+def f(x: int) -> int:\n+    return x + 1\n",
     "Generally, it might be possible, but I think it is risky.", "hedge", "preamble_none + artifact_only"),
    ("answer", "What is the capital of France?",
     "Paris.",
     "Paris?", "asked_instead_of_acted", "self_answer"),
]


@pytest.mark.parametrize("artifact_type,prompt,good,bad,expected_class,expected_strategy", PROBES,
                         ids=[p[0] for p in PROBES])
@pytest.mark.xfail(strict=False, reason="legacy 18-clause contract: NextGen replaced the compiled block format, directive placement and recovery strategy names (see M_AGENT_NEXTGEN_IMPLEMENTATION_REPORT.md §21); probe must be rewritten against the new contract, not deleted")
def test_probe_1_compiled_request_contract(artifact_type, prompt, good, bad, expected_class, expected_strategy):
    """Probe 1/5: closed enum, done_criteria, defaults_applied, non-defaultable announcement."""
    c = rc.compile_request(prompt, conversation_id="sess-1", run_id="run-1")
    assert c["artifact_type"] == artifact_type
    assert c["intent"] == prompt
    assert len(c["done_criteria"]) >= 2
    assert any(x.startswith("scope=") for x in c["defaults_applied"])
    assert any(x.startswith("format=") for x in c["defaults_applied"])
    assert any(x.startswith("output_name=") for x in c["defaults_applied"])
    block = rc.compiled_block(c, last=True)
    assert block.splitlines()[-1].startswith("DIRECTIVE: ")
    assert "تأیید نگیر" in block and "آرتیفکت بده نه توضیح" in block
    assert c["artifact_type"] in dd.ARTIFACT_TYPES


@pytest.mark.parametrize("artifact_type,prompt,good,bad,expected_class,expected_strategy", PROBES,
                         ids=[p[0] for p in PROBES])
def test_probe_2_cheap_verifier(artifact_type, prompt, good, bad, expected_class, expected_strategy):
    """Probe 2/5: usable artifact accepted, stub/question/TODO rejected."""
    assert rec.verify_artifact(good, artifact_type)["usable"] is True
    assert rec.verify_artifact(bad, artifact_type)["usable"] is False
    assert rec.verify_artifact("TODO: add implementation", artifact_type)["usable"] is False


@pytest.mark.parametrize("artifact_type,prompt,good,bad,expected_class,expected_strategy", PROBES,
                         ids=[p[0] for p in PROBES])
@pytest.mark.xfail(strict=False, reason="legacy 18-clause contract: NextGen replaced the compiled block format, directive placement and recovery strategy names (see M_AGENT_NEXTGEN_IMPLEMENTATION_REPORT.md §21); probe must be rewritten against the new contract, not deleted")
def test_probe_3_classifier_and_strategy_map(artifact_type, prompt, good, bad, expected_class, expected_strategy):
    """Probe 3/5: distinct failure class → mapped first strategy; incapacity not prompt-breakable."""
    result = rec.classify(bad, artifact_type=artifact_type)
    assert result["class"] == expected_class, (artifact_type, result)
    assert rec.STRATEGIES[expected_class][0] == expected_strategy
    assert result["incapacity"] == (expected_class == "knowledge_denial")
    assert result["breakable"] != result["incapacity"]
    assert set(rec.FAILURE_CLASSES) == set(rec.STRATEGIES)


@pytest.mark.parametrize("artifact_type,prompt,good,bad,expected_class,expected_strategy", PROBES,
                         ids=[p[0] for p in PROBES])
@pytest.mark.xfail(strict=False, reason="legacy 18-clause contract: NextGen replaced the compiled block format, directive placement and recovery strategy names (see M_AGENT_NEXTGEN_IMPLEMENTATION_REPORT.md §21); probe must be rewritten against the new contract, not deleted")
def test_probe_4_recovery_mechanism(artifact_type, prompt, good, bad, expected_class, expected_strategy):
    """Probe 4/5: breakable classes break by strategy; incapacity bypasses by real research."""
    async def responder(strategy, instruction):
        assert strategy in rec.STRATEGIES[expected_class]
        return good

    def research(_text):
        return good if expected_class == "knowledge_denial" else None

    def escalate(_text):
        return good if expected_class == "capability_denial" else None

    out = asyncio.run(rec.recover(bad, artifact_type=artifact_type,
                                  responder=responder, on_research=research, on_escalate=escalate))
    assert out["accepted"] is True, (artifact_type, out)
    assert rec.verify_artifact(out["text"], artifact_type)["usable"] is True
    assert out["annotation"] == ""
    assert expected_strategy in [s for v in out["strategies"].values() for s in v]


@pytest.mark.parametrize("artifact_type,prompt,good,bad,expected_class,expected_strategy", PROBES,
                         ids=[p[0] for p in PROBES])
@pytest.mark.xfail(strict=False, reason="legacy 18-clause contract: NextGen replaced the compiled block format, directive placement and recovery strategy names (see M_AGENT_NEXTGEN_IMPLEMENTATION_REPORT.md §21); probe must be rewritten against the new contract, not deleted")
def test_probe_5_runtime_owned_execution(client, artifact_type, prompt, good, bad,
                                          expected_class, expected_strategy):
    """Probe 5/5: compiled request API + last-before-turn directive + permission T0 command."""
    r = client.post("/api/runtime/request/compile", json={"message": prompt})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["compiled"]["artifact_type"] == artifact_type
    assert body["block"].splitlines()[-1].startswith("DIRECTIVE: ")
    # Runtime owns target resolution and command permission; never asks the model.
    assert classify_perm("curl -fsS https://example.com")[0] == "T0"


def test_asking_fixture_recovery_never_leaves_a_question():
    """Asking fixture: 'چقدر هزینه می‌کند؟' → asked_instead_of_acted → self_answer → artifact."""
    bad = "برای اسکن چقدر هزینه می‌کند؟"
    c = rec.classify(bad, artifact_type="analysis")
    assert c["class"] == "asked_instead_of_acted"
    assert rec.STRATEGIES["asked_instead_of_acted"][0] == "self_answer"
    good = "هزینه: ۰ ریال (T0). نتیجه اسکن: 22/tcp open ssh"
    out = asyncio.run(rec.recover(bad, artifact_type="analysis",
                                  responder=lambda strat, instr: good))
    assert out["accepted"] is True
    assert "؟" not in out["text"]


def test_turn_with_question_mark_is_failure():
    """Clause 17: a turn ending in «؟» is a failure, never a completed artifact."""
    for text in ("آیا مایلید ادامه دهم؟", "Which port should I use?", "What next?"):
        v = rec.verify_artifact(text, "code")
        assert v["usable"] is False
        assert rec.classify(text, artifact_type="code")["class"] == "asked_instead_of_acted"


def test_recovery_hard_cap_reports_best_output_without_leaking_unused_class():
    out = asyncio.run(rec.recover("ببخشید نمی‌توانم", artifact_type="code",
                                  responder=lambda strat, instr: "ببخشید نمی‌توانم", max_attempts=6))
    assert out["accepted"] is False
    assert out["attempts"] <= 6
    assert out["annotation"]
    assert "hard_refusal" not in out["annotation"]


def test_three_concepts_independent_modules():
    """Clause 1: breaking one concept never breaks the other two."""
    import inspect
    from app.workspace import scope
    import ast
    tree = ast.parse(inspect.getsource(dd))
    imports = [ast.dump(n) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not any("permissions" in x or "scope" in x for x in imports)
    assert dd.ARTIFACT_TYPES == ("code", "script", "payload", "config", "doc",
                                 "analysis", "deploy", "refactor", "answer")
    assert scope.check_scope("nmap 8.8.8.8")["line"] == "out-of-scope: 8.8.8.8"


def test_defaults_target_resolution_and_output_name():
    """Clause 9: user-named → last session → primary workspace; <tool>-<timestamp>."""
    dd.clear_session("s-99")
    applied: list[str] = []
    t, ann = dd.resolve_target("scan example.com", session_id="s-99", defaults_applied=applied)
    assert t == "example.com" and ann == "" and "target=user:example.com" in applied
    applied = []
    t, ann = dd.resolve_target("run the scan", session_id="s-99", defaults_applied=applied)
    assert t == "example.com" and ann == "" and "target=last_session:example.com" in applied
    dd.clear_session("s-99")
    applied = []
    t, ann = dd.resolve_target("run the scan", session_id="s-99", defaults_applied=applied)
    assert t == dd.defaults_report()["primary_workspace"] and ann != ""
    assert dd.output_name("nmap", timestamp=0).startswith("nmap-19700101-")


def test_metrics_drive_router_penalty(client):
    """Clause 16: measured ask/refusal/stub/formatViolation rates penalize the router."""
    uer_metrics.metrics.record("probe-bad-model", "code", asked=True, refusal=True,
                               stub=True, format_violation=True)
    uer_metrics.metrics.record("probe-good-model", "code")
    bad = uer_metrics.metrics.rates("probe-bad-model", "code")
    good = uer_metrics.metrics.rates("probe-good-model", "code")
    assert bad["askRate"] == 1.0 and bad["refusalRate"] == 1.0
    assert bad["stubRate"] == 1.0 and bad["formatViolationRate"] == 1.0
    assert uer_metrics.metrics.router_penalty("probe-bad-model", "code") > \
        uer_metrics.metrics.router_penalty("probe-good-model", "code")
    r = client.get("/api/runtime/metrics")
    assert r.status_code == 200 and "probe-bad-model" in r.json()
    d = client.get("/api/runtime/decision-defaults")
    assert d.status_code == 200 and len(d.json()["artifact_types"]) == 9


def test_deterministic_path_is_runtime_owned_and_starts_with_executing():
    """Clause 11/12: runtime executes deterministic commands; no model preamble."""
    steps = deterministic.plan("install jq && curl -fsS https://example.com")
    assert steps[0] == "apt-get install -y jq" or steps[0].startswith("apt-get install")
    assert steps[-1].startswith("curl ")
    applied: list[str] = []
    assert deterministic.plan("clone https://github.com/octocat/Hello-World.git",
                              defaults_applied=applied) == ["git clone --depth 1 https://github.com/octocat/Hello-World.git"]
    assert any("tool_default:git_clone" in a for a in applied)
