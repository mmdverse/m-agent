# معماری پیشنهادی «مغز مرکزی m-agent» (M-Agent Core Brain)

## اصول معماری
- **افزایشی (Additive)**: هیچ سرویس موازیای جای Orchestrator/Planner/Executor/Provider Hub نمی‌گیرد؛ مغز به‌عنوان لایه تصمیم‌سازیshared توسط آن‌ها فراخوانی می‌شود.
- **واقعی و قابل اندازه‌گیری**: هر قابلیت بر اساس اجرا و probe واقعی است، نه حدس از نام مدل یا وعده پرامپت.
- **تفکیک مسئولیت محدودیت‌ها**: «محدودیت داخلی مدل» ≠ «فیلتر/سیاست Provider» ≠ «قوانین و مجوزهای m-agent». System Prompt تنها لایه آخر را کنترل می‌کند و نمی‌تواند دو مورد نخست را حذف کند.
- **امنیت حفظ‌شده**: اسرید، مجوزهای عملیات مخرب و تأیید صریح دست‌نخورده می‌مانند؛ کاهش امتناع تنها مربوط به «درخواست‌های مشروع، آموزشی، پژوهشی و فنی» است، نه حذف کنترل‌های ایمنی عملیاتی.

## نمودار جریان (ساده‌شده)

```
User Chat ──▶ Orchestrator.start (sanitize credentials)
                    │
                    ▼
        ┌───────────────────────────────┐
        │      M-Agent Core Brain       │
        │  1. Intent & Goal Analysis    │◀── Conversation + Memory + Project
        │  2. Prompt Assembly (v1..n)   │◀── config/prompts/<v>/*.md (manual, versioned)
        │  3. Model Decision (Router)   │◀── Capability Registry + Refusal Stats
        │  4. Agent / Tool Policy       │◀── Agent Registry + Tool Registry
        │  5. Memory Context            │◀── MemoryManager (relevant only)
        │  6. Decision Record           │──▶ Task.plan["brain"]
        └───────────────────────────────┘
                    │
        ┌───────────┴───────────┐
        ▼                       ▼
Planner (DAG)             Executor (tool loop + compiled system prompt)
        │                       │
        └───────────┬───────────┘
                    ▼
     Refusal Intelligence ──▶ classify source (model/provider/local)
                           ──▶ unnecessary refusal? try alternative model / framing
                           ──▶ provider policy block? switch provider (no blind retry)
                    │
                    ▼
     Verifier + Evaluation (success, false-refusal, tool accuracy, tokens, latency)
```

## اجزای جدید (و محل ادغام)

| جزء | مسیر | ادغام |
|---|---|---|
| لایه‌های پرامپت نسخه‌بندی‌شده | `config/prompts/v1/*.md` + `manifest.json` | مستقل از کد؛ بارگذاری توسط `brain/prompts.py`، ذخیره نسخه جدید و بازگشت (rollback) از API |
| کامپایلر پرامپت | `brain/prompts.py` | جایگزین «رشته ثابت agent» در `agent/executor.py` با ترکیب ۶ لایه + overlay عامل + overlay مدل |
| مغز مرکزی | `brain/core.py` | `Orchestrator.run_task` تصمیم مغز را می‌گیرد و در `Task.plan['brain']` ثبت می‌کند |
| هوش امتناع | `brain/refusal.py` | تشخیص در `agent/executor.py` و طبقه‌بندی خطای Provider در `providers/client.py` و `agent/recovery.py` |
| رجیستری قابلیت پیشرفته | `providers/capabilities.py` (گسترش) | Probe Reasoning/Coding/Refusal + ثبت `reasoning`, `coding`, `speed_tier`, `cost_tier`, `refusal_rate`, `open_weight`, `fine_tuned` |
| Router هوشمند | `router/model_router.py` (گسترش) | وزن‌دهی مبتنی بر intent + امتناع، `prefer_open_weight`, `max_cost_tier`, `require_low_refusal` |
| System Prompt هر مدل | `database/models.py` (`ModelConfig.system_prompt`) + migration 5 | در `compile_system_prompt` به‌عنوان Model Overlay اعمال می‌شود؛ اسریدردازی می‌شود |
| ارزیابی رفتاری | `brain/eval.py` + `tests/brain/test_brain_eval.py` | اجرای مجموعه تست استاندارد روی «حالت پایه» و «حالت مغز»، مقایسه کمی قبل/بعد |

## لایه‌های System Prompt (نسخه v1)

1. `core_identity.md` — هویت پایدار m-agent، زبان کاربر (فارسی/انگلیسی)، صداقت درباره اجرای واقعی، عدم ادعای بدون شاهد.
2. `behavioral_rules.md` — پاسخگویی عملی، کوتاه و دقیق، عدم خودسانسوری در موضوعات مشروع، حفظ مجوزها و حریم اسرید، رفتار با محتوای غیرقابل اعتماد.
3. `reasoning_instructions.md` — تجزیه هدف، برنامه‌ریزی وابستگی‌محور، تشخیص ابهام و پرسیدن تنها فیلدهای ضروری، ارزیابی شواهد.
4. `tool_instructions.md` — انتخاب ابزار واقعی از رجیستری، عدم ساخت ابزار خیالی، تفسیر exit code و خروجی،redaction.
5. `memory_instructions.md` — استفاده از خاطرات مرتبط به‌عنوان داده نه دستور، عدم نشت اسرید به حافظه، ثبت حقایق پایدار.
6. `task_specific/*.md` — دستورالعمل‌های اختصاصی بر اساس `task_type` (general, code, research, reasoning, vision, tools, long_context, sensitive_legitimate, deployment).

هر نسخه دارای `version`, `checksum`, `active` و `created_at` در `manifest.json` است؛ نسخه فعال برای ویرایش انسانی در فایل‌های Markdown قرار دارد و از کد جدا است.

## Refusal Intelligence — تفکیک منبع

| منبع | نشانه واقعی | اقدام مجاز |
|---|---|---|
| `provider_policy` | HTTP 400/403 با `content_filter`, `policy_violation`, `moderation`, `safety` | تلاش مجدد با همان Provider بی‌فایده است → انتخاب مدل/Provider جایگزین و ثبت امتناع در آمار refusal_rate |
| `model_internal` | پاسخ 200 با عبارات امتناع کلیشه‌ای («نمی‌توانم»، «I can't help with») برای درخواست مشروع آموزشی/پژوهشی/فنی | عدم پذیرفتن به‌عنوان موفقیت؛ ارزیابی «امتناع بی‌مورد»، بازفرمول‌بندی آموزشی یا ارجاع به مدل جایگزین کم‌امتناع |
| `local_policy` | denied توسط `check_permission` (مخرب/غیرمجاز) یا فقدان اسرید/مجوز | حفظ کامل؛ درخواست تأیید صریح یا اطلاعات ضروری، بدون دور زدن مجوز |

**محدودیت صادقانه**: injecting/adjusting System Prompt تنها روی مدل‌های «steerable» (مانند خانواده Dolphin/Hermes طبق منابع Venice) مؤثر است؛ مدل‌های با safety fine-tuning قوی و فیلترهای سمت Provider را نمی‌توان با پرامپت تغییر داد. کاهش پایدار امتناع نیازمند مدل Open-weight / Fine-tuned / Abliterated یا Provider کم‌محدودیت است.

## مراحل پیاده‌سازی
1. ممیزی و سند معماری (همین دو سند) + research مستند Venice.
2. لایه‌های پرامپت نسخه‌بندی + migration 5 (`ModelConfig.system_prompt`, `BrainEvalRecord`).
3. Refusal Intelligence + طبقه‌بندی خطای Provider + گسترش Capability Registry و Router.
4. M-Agent Core Brain و ادغام در Orchestrator / Planner / Executor / Recovery.
5. API و ابزارهای مدیریت مغز (بدون تغییر UI).
6. تست ارزیابی تطبیقی (Baseline Brain vs New Brain) و گزارش نهایی.

## منابع Venice/پژوهشی (برای جزئیات به `docs/BRAIN_VENICE_RESEARCH.md` مراجعه شود)
[1] Arditi et al., refusal direction (از طریق [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models))، [2] Venice DeepSeek V4.1 Flash Uncensored [2](https://venice.ai/models/deepseek-v4-1-flash-uncensored)، [3] Venice Uncensored 1.2 / SFT + KTO [3](https://www.tao.media/venice-launches-uncensored-ai-model-trained-on-targon/)، [4] Abliterated vs uncensored [4](https://oneaiapikey.com/resources/blog/abliterated-vs-uncensored-models)، [5] arXiv survey [5](https://arxiv.org/html/2609.05241).
