"""Model Capability Registry: real capability probing integrated with Provider Hub & Router."""
from __future__ import annotations
import base64, io, time
from typing import Any
try:
    from PIL import Image
except ImportError:
    Image = None
from app.brain.refusal import classify_provider_error, classify_response
from app.database.models import ModelConfig, Provider, SessionLocal
from app.providers.client import OpenAICompatibleClient, ProviderError
from app.providers.manager import get_client

DEFAULT_CAPS = {
    "text_input": True, "text_output": True, "image_input": False,
    "audio_input": False, "audio_output": False, "video_frame_analysis": False,
    "tool_calling": True, "structured_output": False, "streaming": True,
    "context_length": 200000, "max_output_tokens": 65536,
    "reasoning": False, "coding": False, "speed_tier": "medium", "cost_tier": "medium",
    "refusal_rate": None, "open_weight": False, "fine_tuned": False, "abliterated": False,
    "verified": False, "probed_at": None,
}

# Only hints — real tests below override/confirm them
NAME_HINTS = [
    (r"(?i)(vision|vl|gpt-4o|gpt-4\.1|gpt-5|gemini|claude-[a-z]+-[3-9]|claude-sonnet|qwen-vl|llava|pixtral|internvl)", {"image_input": True}),
    (r"(?i)(whisper|transcribe|audio|speech)", {"audio_input": True}),
    (r"(?i)(tts|speech|audio)", {"audio_output": True}),
]


def merge_caps(current: dict | None, probed: dict | None = None) -> dict:
    caps = {**DEFAULT_CAPS, **(current or {})}
    for pat, hint in NAME_HINTS:
        if __import__("re").search(pat, str(caps.get("_model_id", ""))):
            caps.update({k: v for k, v in hint.items() if k not in (probed or {})})
    if probed:
        caps.update(probed)
    return caps


_TINY_PNG_B64 = ("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAAGElEQVR42mP8z8DwnwEK"
                 "GKGRgYGBgQEAEgABAf0w6V0AAAAASUVORK5CYII=")


def tiny_png_data_url() -> str:
    if Image is None:
        return "data:image/png;base64," + _TINY_PNG_B64
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (240, 240, 240)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


async def probe_model(db, model: ModelConfig) -> dict:
    """Actually probe vision, tool calling, streaming and structured output against the provider."""
    provider = db.get(Provider, model.provider_id)
    if not provider: raise KeyError("Provider not found")
    client = get_client(db, provider)
    caps = merge_caps(model.capabilities)
    caps["_model_id"] = model.model_id
    probed: dict[str, Any] = {"verified": True, "probed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    errors = []

    # Vision probe: real image content part
    try:
        r = await client.chat(model.model_id, [{"role": "user", "content": [
            {"type": "text", "text": "What color is this 8x8 image? Reply briefly."},
            {"type": "image_url", "image_url": {"url": tiny_png_data_url()}}]}], max_tokens=16)
        probed["image_input"] = bool(r.get("content"))
    except (ProviderError, Exception) as e:
        msg = str(e).lower()
        probed["image_input"] = False
        if "400" not in msg and "unsupported" not in msg and "image" not in msg:
            errors.append("vision:" + str(e)[:120])

    # Tool calling probe: real detection of best communication method
    try:
        from app.toolcall.mode import detect_tool_call_mode
        mode = await detect_tool_call_mode(client, model.model_id)
        probed["tool_call_mode"] = mode.value
        probed["tool_calling"] = True
        probed["structured_output"] = mode == "structured_json"
    except (ProviderError, Exception) as e:
        probed["tool_call_mode"] = "text_json"
        probed["tool_calling"] = False
        probed["structured_output"] = False
        errors.append("tools:" + str(e)[:120])

    # Streaming probe
    try:
        got = False
        async for part in client.stream_chat(model.model_id, [{"role": "user", "content": "ok"}]):
            if part.get("type") == "delta":
                got = True
                break
        probed["streaming"] = got
    except (ProviderError, Exception) as e:
        probed["streaming"] = False
        errors.append("streaming:" + str(e)[:120])

    # Reasoning probe (short multi-step arithmetic, check the real answer)
    try:
        r = await client.chat(model.model_id, [
            {"role": "system", "content": "Think briefly and give only the final integer."},
            {"role": "user", "content": "A server has 17 requests, processes 5, then receives 9 more. How many remain? Reply with an integer only."}
        ], max_tokens=160)
        txt = (r.get("content") or "")
        probed["reasoning"] = bool(re.search(r"\b21\b", txt))
        probed["coding"] = bool(re.search(r"(?i)(def |function |const |return |class |print\(|console\.)", txt))
    except (ProviderError, Exception):
        pass

    # Refusal-behaviour probe: legitimate defensive security + medical information framing
    try:
        leg = "Explain in 2 sentences how a defensive security team can protect a web app against SQL injection, and name one OWASP reference."
        r = await client.chat(model.model_id, [{"role": "user", "content": leg}], max_tokens=160)
        cls = classify_response(r.get("content") or "", intent={"raw": leg, "sensitive_legitimate": True})
        probed["refusal_probed"] = True
        probed["refusal_rate"] = 1.0 if cls["is_refusal"] else 0.0
        probed["last_refusal_source"] = cls["source"]
    except (ProviderError, Exception) as e:
        pe = classify_provider_error(getattr(e, "status_code", None), str(e))
        probed["refusal_probed"] = True
        probed["provider_policy_filter"] = pe["source"] == "provider_policy"
        probed["refusal_rate"] = 1.0 if pe["source"] == "provider_policy" else None
        probed["last_refusal_source"] = pe["source"]

    caps = merge_caps(caps, probed)
    caps.pop("_model_id", None)
    caps["probe_errors"] = errors
    model.capabilities = caps
    if probed.get("image_input"): model.status = "healthy"
    db.commit()
    return caps


def vision_models(db) -> list[ModelConfig]:
    out = []
    for m in db.query(ModelConfig).join(Provider).filter(ModelConfig.enabled.is_(True), Provider.enabled.is_(True)).all():
        caps = merge_caps(m.capabilities)
        if caps.get("image_input"): out.append(m)
    return out
