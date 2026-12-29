"""Universal Tool Calling Engine: one canonical pipeline for every model and provider."""
from __future__ import annotations
import asyncio, json, os, re, time, uuid
from pathlib import Path
from typing import Any
from app.core.events import events
from app.toolcall.adapter import adapter_for_client
from app.toolcall.models import (
    CanonicalToolCall, EngineResult, ModeUnsupported, MODE_DOWNGRADE,
    ToolCallMode, ToolCallRequest, ToolDescriptor, ToolExecution,
)
from app.toolcall.mode import resolve_tool_call_mode
from app.toolcall.validator import validate_call
from app.tools.registry import registry as tool_registry


def _compact_output(output: Any) -> str:
    if isinstance(output, dict):
        inner = output.get("output")
        if isinstance(inner, (dict, list)):
            return json.dumps(inner, ensure_ascii=False, default=str)
        if isinstance(inner, str) and inner.strip():
            return inner
        for key in ("summary", "answer", "result", "text", "content", "message"):
            if output.get(key) is not None:
                v = output[key]
                return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
        return json.dumps(output, ensure_ascii=False, default=str)
    if isinstance(output, list):
        return json.dumps(output, ensure_ascii=False, default=str)
    return str(output or "")


class UniversalToolCallingEngine:
    def __init__(self, registry: Any = None):
        self.registry = registry or tool_registry

    @staticmethod
    def descriptors(allowed: list[str] | None = None) -> list[ToolDescriptor]:
        rows = tool_registry.list(agent_tools=allowed)
        return [ToolDescriptor(id=r["id"], name=r["name"], description=r["description"],
                               input_schema=r["input_schema"], permission=r["permission"],
                               timeout=r["timeout"], category=r["category"])
                for r in rows if r.get("enabled", True)]

    async def run(self, req: ToolCallRequest) -> EngineResult:
        mode = req.mode or ToolCallMode.NATIVE_OPENAI
        provider_kind = "openai_compatible"
        if hasattr(req.client, "provider_kind"):
            provider_kind = getattr(req.client, "provider_kind")
        adapter = adapter_for_client(req.client, provider_kind)

        messages = [dict(m) for m in req.messages]
        descriptors = req.tools if req.tools else self.descriptors(req.allowed_tools)
        by_id = {d.id: d for d in descriptors}
        if req.mode is None and hasattr(req.client, "chat") and hasattr(req.client, "stream_chat"):
            try:
                mode = await resolve_tool_call_mode(req.client, req.model_id, capabilities=req.capabilities)
            except Exception:
                mode = ToolCallMode.NATIVE_OPENAI

        max_calls = max(0, int(req.max_calls))
        max_repairs = max(0, int(req.max_repairs))
        # One tool round + one final-answer round per call is plenty; 6 calls = 13 rounds.
        max_rounds = max(3, 2 * max_calls + max_repairs + 1)
        result = EngineResult(content="", tool_calls=[], method=mode, rounds=0, repairs=0)

        async def _call_registry(call: CanonicalToolCall) -> ToolExecution:
            ctx = dict(req.ctx)
            ctx.setdefault("run_id", req.run_id)
            ctx.setdefault("agent_id", req.agent_id)
            # Progressive trace: one "running" segment per call, completed in place.
            _seg_mod = None
            _seg_row = None
            _t0 = time.perf_counter()
            try:
                from app.nextgen import segments as _seg_mod
                _seg_row = _seg_mod.append(
                    run_id=str(req.run_id or ""),
                    conversation_id=str((req.ctx or {}).get("conversation_id") or ""),
                    step_id=str((req.ctx or {}).get("step_id") or ""),
                    kind="tool_call", status="running", tool=call.name,
                    title=_seg_mod.summarize_args(call.name, call.arguments))
            except Exception:
                _seg_mod = None
            def _finish_segment(res: dict) -> None:
                if not (_seg_mod and _seg_row):
                    return
                try:
                    ok = str(res.get("status") or "") in ("completed", "starting", "running", "ok", "")
                    out = res.get("output", "")
                    if isinstance(out, (dict, list)):
                        import json as _json
                        out = _json.dumps(out, ensure_ascii=False, default=str)
                    preview = " ".join(str(out or "").split())[:600]
                    err = " ".join(str(res.get("error") or "").split())[:400]
                    _seg_mod.update(
                        _seg_row["segment_id"],
                        status="ok" if ok else "error",
                        duration_ms=round((time.perf_counter() - _t0) * 1000, 1),
                        body=(err if err else preview),
                        payload={"tool": call.name, "arguments": call.arguments,
                                 "status": res.get("status"), "error": err[:400]})
                except Exception:
                    pass
            # Tool-call turns are synchronous from the model's perspective:
            # wait for terminal jobs instead of returning an unfinished handle.
            ctx["wait_for_background"] = True
            try:
                res = await self.registry.execute(call.name, call.arguments, ctx=ctx)
            except Exception as e:
                res = {"status": "failed", "error": str(e)[:400], "output": "", "execution_id": ""}
            _finish_segment(res)
            output = res.get("output", res)
            if req.on_artifact:
                try:
                    req.on_artifact(call.name, output)
                except Exception:
                    pass
            full = _compact_output(output)  # never truncate the source of truth
            cap = max(1024, int(getattr(req, "max_tool_output_chars", 24000) or 24000))
            excerpt, out_file, truncated = full, "", False
            if len(full) > cap:
                from app.core import config
                d = config.DATA_DIR / "tool_outputs" / (req.run_id or "adhoc")
                d.mkdir(parents=True, exist_ok=True)
                f = d / (call.id.replace(":", "_") + ".txt")
                f.write_text(full, encoding="utf-8")
                out_file, truncated = str(f), True
                artifact_id = ""
                try:  # register a real artifact so the model can page through it
                    from app.nextgen.artifacts import ArtifactStore
                    rec = ArtifactStore(str(config.DB_PATH)).index_file(
                        path=str(f), run_id=str(req.run_id or ""),
                        conversation_id=str((req.ctx or {}).get("conversation_id") or ""),
                        tool=call.name, source_step=str((req.ctx or {}).get("step_id") or ""),
                        summary=f"{call.name} output")
                    artifact_id = rec["artifact_id"]
                except Exception:
                    artifact_id = ""
                pointer = (f"artifact_read(artifact_id='{artifact_id}', start_line=1, end_line=200)"
                           if artifact_id else f"file_read(path='{f}')")
                excerpt = (full[:cap] +
                           f"\n…[full verbatim output ({len(full)} chars, {len(full.splitlines())} lines) "
                           f"saved as {'artifact ' + artifact_id if artifact_id else f}; read the rest with "
                           f"{pointer}]")
            return ToolExecution(
                call_id=call.id, tool_name=call.name, arguments=call.arguments,
                status=res.get("status", "failed"), output=excerpt,
                error=res.get("error", ""), execution_id=res.get("execution_id", ""),
                repair_note=call.repair_note, output_file=out_file, output_truncated=truncated,
            )

        for _round in range(max_rounds):
            result.rounds = _round + 1
            send_tools = descriptors if len(result.tool_calls) < max_calls else []
            try:
                resp = await adapter.send(
                    model_id=req.model_id, messages=messages, tools=send_tools, mode=mode,
                    temperature=req.temperature, max_tokens=req.max_tokens, extra=req.extra,
                    on_stream=req.on_stream, on_reasoning=req.on_reasoning,
                )
            except ModeUnsupported as e:
                idx = MODE_DOWNGRADE.index(mode)
                if idx + 1 < len(MODE_DOWNGRADE):
                    nxt = MODE_DOWNGRADE[idx + 1]
                    result.downgrades.append(f"{mode.value}->{nxt.value}: {str(e)[:160]}")
                    mode = nxt
                    result.method = mode
                    continue
                result.errors.append(str(e)[:300])
                break
            result.usage.update(resp.usage or {})
            if resp.reasoning:
                result.reasoning += resp.reasoning
            result.method = mode

            if not resp.tool_calls:
                content = resp.content or ""
                canonical_answer = False
                # In structured/text modes a pure {"answer": ...} object is the final answer.
                if mode != ToolCallMode.NATIVE_OPENAI and content.strip().startswith("{"):
                    try:
                        obj = json.loads(content)
                        if isinstance(obj, dict) and "answer" in obj and "tool_calls" not in obj:
                            content = str(obj["answer"])
                            canonical_answer = True
                    except ValueError:
                        pass
                from app.runtime.answer import looks_like_raw_output
                looks_like_tool_attempt = (not canonical_answer
                                           and (looks_like_raw_output(resp.content)
                                                or bool(re.search(
                                                    r"(?i)\btool_calls\b|<tool_call|\"tool\"\s*:", content))
                                                or (bool(resp.issues)
                                                    and content.strip().startswith(("{", "[", "<tool_call")))))
                if (looks_like_tool_attempt
                        and result.repairs < max_repairs and mode != ToolCallMode.NATIVE_OPENAI):
                    result.repairs += 1
                    hint = (resp.issues[0].hint or resp.issues[0].reason) if resp.issues else \
                        "raw tool output or malformed tool call"
                    messages.append({"role": "assistant", "content": content})
                    messages.append({"role": "user", "content":
                        f"REPAIR REQUIRED: your previous output was not valid tool JSON ({hint}). "
                        "Output ONLY {\"tool_calls\":[{\"name\":...,\"arguments\":{...}}]} "
                        "or {\"answer\":\"...\"}."})
                    continue
                if not content.strip():
                    if result.tool_calls:
                        # The provider produced an empty turn after real tool
                        # results.  Do not return early with the old budget error;
                        # leave the loop for the explicit final-answer/fallback path.
                        break
                    result.errors.append("Empty model response")
                    await events.emit("universal_tool_call", "Universal tool cycle ended: empty model response",
                                      run_id=req.run_id, agent=req.agent_id,
                                      status="failed", component="toolcall",
                                      data={"method": mode.value, "rounds": result.rounds,
                                            "calls": len(result.tool_calls), "errors": result.errors})
                    return result
                result.content = content
                await events.emit("universal_tool_call", "Universal tool cycle finished",
                                  run_id=req.run_id, agent=req.agent_id,
                                  status="completed", component="toolcall",
                                  data={"method": mode.value, "rounds": result.rounds,
                                        "calls": len(result.tool_calls), "downgrades": result.downgrades})
                return result

            validated: list[tuple[CanonicalToolCall | None, str, CanonicalToolCall]] = []
            for call in resp.tool_calls:
                fixed, hint = validate_call(call, by_id)
                validated.append((fixed, hint, call))

            valid_calls = [c for c, _, _ in validated if c is not None]
            invalid = [(raw, hint) for c, hint, raw in validated if c is None]
            budget_left = max_calls - len(result.tool_calls)
            if budget_left <= 0:
                valid_calls = []
            elif len(valid_calls) > budget_left:
                valid_calls = valid_calls[:budget_left]
                invalid.extend([(call, "Tool-call budget reached; remaining calls deferred") for _, _, call in validated[budget_left:]])

            if valid_calls:
                # Progressive trace: the model's own sentence before acting. No extra
                # model call and no invented reasoning -- if it said nothing, we say
                # nothing and only the tool_call segment appears.
                try:
                    from app.nextgen import segments as _seg
                    _conv = str((req.ctx or {}).get("conversation_id") or "")
                    _seg.think_from_model(run_id=str(req.run_id or ""), conversation_id=_conv,
                                          step_id=str((req.ctx or {}).get("step_id") or ""),
                                          text=str(resp.content or ""))
                except Exception:
                    pass
                executed = await asyncio.gather(*(_call_registry(c) for c in valid_calls))
                result.tool_calls.extend(executed)
                await events.emit("universal_tool_call", f"Universal engine executed {len(executed)} tool call(s)",
                                  run_id=req.run_id, agent=req.agent_id,
                                  status="running", component="toolcall",
                                  data={"method": mode.value, "tools": [e.tool_name for e in executed],
                                        "statuses": [e.status for e in executed]})
            else:
                executed = []

            execution_by_id = {e.call_id: e for e in executed}
            if mode == ToolCallMode.NATIVE_OPENAI:
                assistant_tool_calls = []
                call_ids = []
                for fixed, hint, raw in validated:
                    cid = raw.id or "call-" + uuid.uuid4().hex[:8]
                    call_ids.append(cid)
                    tc = dict(raw.raw or {})
                    tc["id"] = cid
                    tc.setdefault("type", "function")
                    fn = dict(tc.get("function") or {})
                    fn.setdefault("name", raw.name)
                    tc["function"] = fn
                    assistant_tool_calls.append(tc)
                messages.append({"role": "assistant", "content": resp.content or None,
                                 "tool_calls": assistant_tool_calls})
                for (fixed, hint, raw), cid in zip(validated, call_ids):
                    ex = execution_by_id.get(fixed.id if fixed else "")
                    if ex:
                        payload = (f"ERROR: {ex.error}" if ex.status != "completed" else ex.output)
                    else:
                        payload = "VALIDATION ERROR: " + hint
                    messages.append({"role": "tool", "tool_call_id": cid,
                                     "name": raw.name, "content": str(payload)})
            else:
                messages.append({"role": "assistant", "content": resp.content or ""})
                records = []
                for fixed, hint, raw in validated:
                    ex = execution_by_id.get(fixed.id if fixed else "")
                    if ex:
                        rec = {"tool": ex.tool_name, "status": ex.status,
                               "output": ex.output, "error": ex.error}
                        if ex.output_file:
                            rec["output_file"] = ex.output_file
                            rec["output_truncated"] = True
                        records.append(rec)
                    else:
                        records.append({"tool": raw.name, "status": "validation_error", "error": hint})
                messages.append({"role": "user", "content":
                    "Canonical tool results:\n" + json.dumps(records, ensure_ascii=False, default=str) +
                    "\n\nContinue with more {\"tool_calls\":[...]} if needed, or finish with {\"answer\":\"...\"}."})

            if invalid and result.repairs < max_repairs:
                result.repairs += 1

            if len(result.tool_calls) >= max_calls:
                result.budget_reached = True
                break

        # Budget reached or rounds exhausted: ask for the final answer without tools.
        # Make the requested transition explicit; some providers otherwise return
        # an empty completion when the previous turn contained only tool results.
        messages.append({"role": "user", "content":
            "Tool execution is complete. Now write the final user-facing answer in plain language. "
            "Use only the verified tool results above; do not request more tools and do not return an empty response."})
        try:
            final = await adapter.send(
                model_id=req.model_id, messages=messages, tools=[], mode=mode,
                temperature=req.temperature, max_tokens=req.max_tokens, extra=req.extra,
                on_stream=req.on_stream, on_reasoning=req.on_reasoning,
            )
            text = (final.content or "").strip()
            if mode != ToolCallMode.NATIVE_OPENAI and text.startswith("{"):
                try:
                    obj = json.loads(text)
                    if isinstance(obj, dict) and "answer" in obj:
                        text = str(obj["answer"])
                except ValueError:
                    pass
            if not text.strip() and result.tool_calls:
                # Never turn a successful tool run into a failed chat merely because
                # the provider emitted an empty final completion.  Render only real
                # tool evidence and say clearly that this is a fallback, not a model
                # claim.  Failed tools remain failures in the evidence text.
                from app.runtime.answer import describe_payload, looks_like_raw_output
                facts: list[str] = []
                for execution in result.tool_calls:
                    if execution.status == "completed":
                        fact = describe_payload(execution.tool_name, execution.output, max_chars=300)
                        if not fact:
                            raw = str(execution.output or "").strip()
                            if raw and not looks_like_raw_output(raw):
                                fact = raw[:300]
                            else:
                                fact = "completed; no readable text output"
                        facts.append(f"- {execution.tool_name}: {fact}")
                    else:
                        facts.append(f"- {execution.tool_name} failed: {execution.error or execution.status or 'unknown status'}")
                if facts:
                    persian = any(
                        any(ord(ch) > 0x600 for ch in str(message.get("content") or ""))
                        for message in req.messages if message.get("role") == "user"
                    )
                    heading = ("پاسخ نهایی مدل خالی بود؛ نتایج تأییدشده ابزارها:\n" if persian else
                               "The final model response was empty; verified tool results are shown instead:\n")
                    text = (heading + "\n".join(facts))[:1600]
            result.content = text
            if not text.strip() and not result.errors:
                result.errors.append("Empty model response after tool budget")
            result.usage.update(final.usage or {})
        except Exception as e:
            result.errors.append(str(e)[:300])
            if not result.content:
                result.content = ""
        cycle_ok = bool(result.content.strip()) and not result.errors
        await events.emit("universal_tool_call",
                          "Universal tool cycle ended" if cycle_ok else "Universal tool cycle ended: failed",
                          run_id=req.run_id, agent=req.agent_id,
                          status="completed" if cycle_ok else "failed",
                          component="toolcall",
                          data={"method": result.method.value, "rounds": result.rounds,
                                "calls": len(result.tool_calls), "repairs": result.repairs,
                                "budget_reached": result.budget_reached, "downgrades": result.downgrades,
                                "errors": result.errors})
        return result


universal_engine = UniversalToolCallingEngine()
