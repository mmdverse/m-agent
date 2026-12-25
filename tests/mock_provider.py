"""Local OpenAI-compatible mock provider used only by tests (not product code)."""
import json
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse

mock_app = FastAPI()

MOCK_KEY = "sk-test-local-key-1234567890"
mock_app = FastAPI()


@mock_app.get("/v1/models")
def models(authorization: str = Header(default="")):
    if authorization != f"Bearer {MOCK_KEY}":
        raise HTTPException(status_code=401, detail="Invalid API key")
    return {"object": "list", "data": [{"id": "mock-fast", "object": "model"},
                                        {"id": "mock-pro", "object": "model"}]}


@mock_app.post("/v1/chat/completions")
async def completions(body: dict, authorization: str = Header(default="")):
    if authorization != f"Bearer {MOCK_KEY}":
        raise HTTPException(status_code=401, detail="Invalid API key")
    msgs = body.get("messages", [])
    last = msgs[-1] if msgs else {}
    user_text = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
    content = ""
    tool_calls = []
    if last.get("role") == "tool":
        content = f"Verified tool result: {str(last.get('content'))[:400]}"
    elif "Reply with exactly: ok" in user_text:
        content = "ok"
    elif body.get("tools") and ("CALL_TOOL:" in user_text or "tool" in user_text.lower()):
        import re
        m = re.search(r"CALL_TOOL:(\w+)\s*(.*)", user_text)
        name = m.group(1) if m else "search_web"
        arg_str = m.group(2).strip() if m else "test"
        args = {"query": arg_str} if name in ("search_web", "search_news") else {"command": arg_str}
        tool_calls = [{"id": "call_1", "type": "function",
                       "function": {"name": name, "arguments": json.dumps(args)}}]
    else:
        content = f"Mock model '{body.get('model')}' received: {user_text[:120]}"

    model = body.get("model", "mock-fast")
    usage = {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}
    if body.get("stream"):
        def gen():
            if tool_calls:
                tc = tool_calls[0]
                yield "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [
                    {"index": 0, "id": tc["id"], "type": "function",
                     "function": {"name": tc["function"]["name"], "arguments": tc["function"]["arguments"]}}]}}]}) + "\n\n"
                yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}) + "\n\n"
            else:
                for part in (content[i:i+12] for i in range(0, len(content), 12)):
                    yield "data: " + json.dumps({"choices": [{"delta": {"content": part}}]}) + "\n\n"
                yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": usage}) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"id": "chatcmpl-mock", "object": "chat.completion", "model": model,
            "choices": [{"index": 0, "message": msg,
                         "finish_reason": "tool_calls" if tool_calls else "stop"}], "usage": usage}


