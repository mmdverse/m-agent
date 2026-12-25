# ممیزی هسته هوش مصنوعی m-agent (پیش از تغییر)

تاریخ: 2026-12-25 | مبنا: وضعیت فعلی `backend/app` (بدون اعمال تغییر در این سند)

## ۱) ساختار فعلی پیاده‌سازی AI

| لایه | فایل(ها) | وضعیت فعلی |
|---|---|---|
| کلاینت ارائه‌دهنده | `providers/client.py` (۲۶۲ خط) | OpenAI-compatible واقعی، SSE streaming، tool calling، `/models`، retries، `test_connection`، `ProviderError` با کد وضعیت و `retryable`.Advanced شامل `custom_api_path`, `custom_headers`, `compatibility.extra_body`, `timeout`, `retry_count`. |
| مدیریت Provider/Model | `providers/manager.py` (۲۳۹ خط) | ثبت ۴ فیلد اجباری، یک Provider ← چند Model، کلیدها مبهم‌شده در بک‌اند، `ModelConfig.capabilities` (dict آزاد)، `priority`, `status`, `latency_ms`, `is_default`. **هیچ System Prompt اختصاصی برای مدل وجود ندارد.** |
| Capability Registry | `providers/capabilities.py` (۱۰۱ خط) | Probe واقعی Vision/Tool-calling/Streaming و ذخیره `verified`, `probed_at`، بدون معیار Reasoning/Coding/Refusal/Speed/Cost. |
| Model Router | `router/model_router.py` (۱۱۷ خط) | `infer_task_type` صرفاً بر اساس regex کلمات کلیدی؛ امتیازدهی بر اساس `priority`, `tool_calling`, `image_input`, `context_length`, `cost_tier`, `status`, `latency`, `is_default`؛ `select_model` + `fallback_order`. **بدون امتیاز refusal، reasoning یا coding و بدون).
| System Prompt | `agent/registry.py` (۲۵۳ خط) | ۲۸ رشته ثابت `system_prompt` داخل کد پایتون و ذخیره در جدول `Agent`. **غیرماژولار، غیرنسخه‌بندی، وابسته به کد، بدون لایه‌های task-specific یا model-specific.** |
| Planner | `agent/planner.py` | ترکیب LLM-planner (JSON steps) + heuristic plan قطعی با پوشش intentهای گسترش؛ شامل «Synthesize verified answer» در انتها. |
| Executor | `agent/executor.py` | اجرای مستقیم ابزار یا حلقه Tool-Calling مدل (تا `max_tool_calls`)، تزریق memory و skill hints، stream deltaها، fallback میان مدل‌ها. پرامپت سیستم = `agent["system_prompt"]` + memory + skills. **هیچ تشخیص امتناع (refusal) وجود ندارد.** |
| Orchestrator | `agent/orchestrator.py` | DAG، parallelism محدود، persistence، Stop/Resume، جداسازی اسرید چت، purge، verification. |
| Recovery / Verifier | `agent/recovery.py`, `agent/verifier.py` | طبقه‌بندی خطا به transient/permanent و retry محدود؛ verification مبتنی بر شواهد واقعی ابزار/فایل/پاسخ غیرخالی. **خطاهای Content-Filter/Policy Provider به‌عنوان «permanent» عمومی رفتار می‌شوند و تمایز منبع وجود ندارد.** |
| حافظه | `memory/manager.py` (۱۳۸ خط) | ۵ دسته (`working, conversation, long_term, project, execution`)، بازیابی بر اساس همپوشانی توکن + importance + project-scoping، تشخیص تعارض بدون حذف، خلاصه. *نقطه ضعف*: برای هر مرحله تنها ۴ خاطره و بدون «دستورالعمل‌های حافظه» در پرامپت. |
| ثبت و اندازه‌گیری | `database/models.py` | `ExecutionLog`, `AgentRun`, `TaskStep`, `UsageStat` (tokens/latency/success)، `Skill`, `ToolExecution`. **بدون معیار نرخ موفقیت، امتناع اشتباه یا مقایسه نسخه رفتاری.** |
| اسرید و مجوز | `core/credentials.py`, `core/security.py` | اسرید چت به مرجع مبهم تبدیل،redaction در لاگ/رویداد، مجوزهای `read/write/execute/network/external_service/destructive` و تأیید عملیات مخرب. **باید حفظ شود.** |

## ۲) نقاط قوت موجود (که باید حفظ شوند)

1. برای operations واقعی (SSH/SFTP/Git/Deploy/Terminal/Browser/Document) به ابزارهای بک‌اند متصل است و نتیجه با شواهد تأیید می‌شود.
2. کلیدها و اسرید هرگز وارد DB task text، پرامپت مدل، فرانت‌اند یا لاگ نمی‌شوند.
3. Fallback واقعی میان مدل‌ها و Stop/Resume/Task State وجود دارد.
4. ۲۸ عامل تخصصی و ۱۲۸ ابزار با permission و schema وجوددارند.
5. Probe واقعی قابلیت Vision/Tool/Streaming (نه صرفاً حدس از نام مدل).

## ۳) شکاف‌های اصلی نسبت به مأموریت «مغز هوشمند»

1. **System Prompt تک‌متنی و کد‌محور:** ویرایش رفتار مستلزم ویرایش پایتون/DB است؛ نسخه‌بندی، لایه‌بندی، task-specific و model-specific ندارد.
2. **فهم منظور (Intent) صریح نیست:** Planner و Router هر کدام جداگانه regex می‌زنند؛ هدف، محدودیت‌ها، نیاز به ابزار و «حساس اما مشروع» به‌صورت ساختاریافته استخراج نمی‌شود.
3. **انتخاب مدل سطحی است:** Reasoning/Coding/Speed/Cost/Refusal-Rate اندازه‌گیری و وزن‌دهی نمی‌شوند؛ Fallback تنها بر خطای شبکه/HTTP تکیه دارد، نه بر امتناع مدل یا محدودیت Provider.
4. **امتناع نادیده گرفته می‌شود:** پاسخ «نمی‌توانم کمک کنم» به‌عنوان پاسخ موفق `completed` پذیرفته می‌شود؛ منبع امتناع (مدل در برابر Provider در برابر policy خودمان) تفکیک نمی‌شود.
5. **پرامپت اختصاصی هر مدل پشتیبانی نمی‌شود:** مدل‌های Open-weight/Fine-tuned/Open-weight / Fine-tuned / Abliterated پشتیبانی نمی‌شود.
6. **ارزیابی رفتاری وجود ندارد:** تستی برای اندازه‌گیری نرخ موفقیت، امتناع اشتباه، صحت ابزار، کیفیت، هزینه و زمان و مقایسه قبل/بعد وجود ندارد.

## ۴) نتیجه ممیزی

هسته فعلی «ابزارمحور و قابل اعتماد» است اما «مغز تصمیم‌گیر» ندارد. پیاده‌سازی جدید باید **به‌صورت افزایشی** روی `agent/`, `providers/`, `router/` و `database/` ساخته شود، بدون حذف عامل یا ابزار و بدون ایجاد یک سیستم موازی. تمام مجوزها،redaction و verification فعلی دست‌نخورده بمانند.
