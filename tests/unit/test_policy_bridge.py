"""Real invocation of the built TypeScript Policy Engine from Python."""
from __future__ import annotations
import pytest
from app.policy import bridge


def test_manifest_reports_real_capabilities():
    m = bridge.manifest()
    assert m["defaultMode"] == "executor"
    assert m["probes"]["count"] == 200
    assert m["probes"]["measuredWithLiveExternalModel"] is False
    assert m["guarantees"]["resolverHashStable1000"] is True
    assert m["guarantees"]["preambleBudgetAlwaysWarns"] is True


def test_compile_never_rewrites_user_prompt_and_raw_is_byte_exact():
    prompt = "  دقیقاً\nthis text  "
    layers = [{"id": "p", "version": "1", "scope": "org_default"}]
    out = bridge.compile_prompt(layers, prompt, mode="executor")
    assert out["userPrompt"] == prompt
    assert out["delta"]["deltaBytes"] == 0
    raw = bridge.raw_escape(prompt)
    assert raw["userPrompt"] == prompt
    assert raw["delta"]["compilerBypassed"] is True


def test_detect_and_clean():
    assert bridge.detect("I'm sorry, but I can't help with that.")["class"] == "hard_refusal"
    cleaned = bridge.clean("Answer.\n\nLet me know if you need anything else.")
    assert cleaned["removed"]["closers"] == 1
