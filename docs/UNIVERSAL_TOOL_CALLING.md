# Universal Tool Calling Engine — ممیزی و معماری

## ممیزی وضعیت فعلی (پیش از پیاده‌سازی)

| لایه | وضعیت پیشین | شکاف |
|---|---|---|
| `providers/client.py` | تنها client OpenAI-compatible با `tools`/`tool_choice="auto"`؛ استخراج `tool_calls` از پاسخ عادی و SSE | هیچ مسیر جایگزینی برای مدل‌های بدون Native Tool Calling وجود نداشت؛ اگر مدل `tools` را نپذیرفت یا نادیده گرفت، چرخه ابزار متوقف می‌شد |
| `providers/capabilities.py` | `probe_model` صرفاً عدم بروز خطای HTTP همراه `tools` را `tool_calling=True` می‌انگاشت | probing واقعی صدور `tool_calls`، تشخیص `structured_output` و انتخاب بهترین روش ارتباطی وجود نداشت |
| `tools/registry.py` | ۱۳۴ ابزار، `openai_schemas()` و `execute()` مرکزی با permission/timeout/credential sanitization | فرمت OpenAI در registry و ایجنت‌ها نشت کرده بود؛ ایجنت‌ها مستقیماً با schema OpenAI سروکار داشتند |
| `agent/executor.py` | حلقهٔ tool calling تعبیه‌شده در مرحلهٔ مدل: `stream_chat(..., tools=...)`، `json.loads`، ارسال `role=tool` | وابسته به Native Tool Calling و فرمت OpenAI؛ خطای JSON به `{}` تبدیل می‌شد؛ اعتبارسنجی و self-repair وجود نداشت؛ چند فراخوانی به‌صورت سریال اجرا می‌شد؛ تعویض مدل/Provider نیازمند تغییر کد ایجنت/executor بود |
| `agent/registry.py`, `agent/planner.py` | ایجنت‌ها تنها `available_tools` و `resource_budget.max_tool_calls` می‌دادند | فاقد لایهٔ انتزاعی مستقل از مدل و روش فراخوانی ابزار |

## معماری یکپارچهٔ جدید (`backend/app/toolcall/`)

```
Agent (prompt + allowed_tools + budget)  ─┐
                                          ├─► UniversalToolCallingEngine ──► ToolRegistry.execute (مرکزی)
Provider/Model capabilities (auto-probe) ─┘            │
                                                       ├─ OpenAICompatibleAdapter (Native)
                                                       ├─ OpenAICompatibleAdapter (Structured JSON)
                                                       └─ OpenAICompatibleAdapter (Text JSON + Parser/Repair)
```

- **فرمت استاندارد داخلی** (`models.py`): `ToolDescriptor`، `CanonicalToolCall`، `CanonicalResponse`، `ToolCallRequest`، `ToolExecution`، `EngineResult`. هر ورودی و خروجی مدل به این فرمت تبدیل می‌شود.
- **شناسایی خودکار** (`mode.py`): `native_openai` ← `structured_json` ← `text_json` با probe واقعی (`utce_probe`) و ذخیره در `ModelConfig.capabilities` (`tool_call_mode`، `tool_calling`، `structured_output`، `tool_call_probed_at`).
- **Parser و اصلاح** (`parser.py`, `validator.py`): استخراج JSON از فنس، متن آزاد، `<tool_call>` و چند فراخوانی؛ تعمیر ویرگول انتهایی، تک‌گویش‌ها، کلیدهای بدون گویش و JSON کوته‌شده؛ اعتبارسنجی نام ابزار و `input_schema` با coercion و ارسال راهنمای مشخص به مدل برای اصلاح.
- **لایهٔ Adapter** (`adapter.py`): قرارداد `ProviderAdapter` و `OpenAICompatibleAdapter`؛ ثبت پرووایدر/مدل جدید تنها با adapter یا تنظیمات اتصال، بدون یک خط تغییر در ایجنت‌ها.
- **حلقهٔ اجرا** (`engine.py`): اجرای هم‌زمان چند فراخوانی در یک مرحله (`asyncio.gather`)، اجرای زنجیره‌ای تا پاسخ نهایی، بازگشت نتیجهٔ ابزار به مدل، self-repair خطاها، downgrade خودکار روش، سقف سراسری تعداد فراخوانی و بودجه، انتشار رویدادهای streaming.
- **یکپارچه‌سازی**: `agent/executor.py` تنها `ToolCallRequest` می‌سازد و `EngineResult` می‌گیرد؛ `providers/capabilities.py` از probe جدید بهره می‌برد؛ `api/tools.py` وضعیت و تشخیص قابلیت را ارائه می‌دهد (`GET /api/tools/capabilities` و `POST /api/tools/detect`).

اضافه یا تعویض هر مدل/Provider: فقط ثبت اتصال یا یک `ProviderAdapter` جدید؛ ایجنت‌ها، planner و Tool Registry دست‌نخورده می‌مانند.
