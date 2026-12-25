# M-Agent Core Brain — پیاده‌سازی و نتایج تأییدشده

## ۱) آنچه پیاده‌سازی شد (افزایشی، بدون سیستم موازی)

| مؤلفه | مسیر | رفتار واقعی |
|---|---|---|
| System Prompt لایه‌ای و نسخه‌بندی | `config/prompts/v1/` (۱۴ فایل Markdown + `manifest.json`) + `backend/app/brain/prompts.py` | ۶ لایه اصلی (Core Identity, Behavioral Rules, Reasoning Instructions, Tool Instructions, Memory Instructions, Task-specific) + Runtime Context + Agent Overlay + Model Overlay. فعال‌سازی نسخه و ویرایش لایه تنها با فایل/API و بدون تغییر کد؛ checksum و redaction اسرید در کامپایلر. |
| مغز تصمیم‌گیر | `backend/app/brain/core.py`, `brain/intent.py` | استخراج ساختاریافته هدف/محدودیت/ابزار/حساسیت مشروع، تصمیم مدل+عامل+پرامپت+حافظه، ثبت تصمیم در `Task.plan['brain']` و جدول `brain_decisions`. |
| هوش امتناع | `backend/app/brain/refusal.py` + ادغام در `executor.py`, `orchestrator.py`, `recovery.py` | تفکیک سه منبع: `local_policy` (مجوزهای محلی دست‌نخورده)، `provider_policy` (HTTP 400/403 filter → تغ Provider/مدل بدون retry کور)، `model_internal` (امتناع کلیشه‌ای 200 در درخواست مشروع → علامت‌گذاری به‌عنوان ناموفق و تلاش مدل جایگزین). |
| Router هوشمند | `router/model_router.py` (گسترش) + `providers/capabilities.py` (گسترش) | وزن‌دهی براساس `reasoning`, `coding`, `tool_calling`, `image_input`, `audio_input`, `context_length`, `speed_tier`, `cost_tier`, `refusal_rate`, `open_weight/fine_tuned/abliterated`؛ probe واقعی Reasoning، Coding و Refusal روی legitimate prompts؛ `avoid_provider_policy` در fallback. |
| System Prompt اختصاصی مدل | `ModelConfig.system_prompt` + migration 5 + `schemas`/`manager`/`brain/api.py` | هر مدل می‌تواند Overlay جداگانه داشته باشد؛ به‌عنوان لایه آخر ترکیب می‌شود، در APIها بازگردانده می‌شود و اسریدردازی می‌شود. |
| ارزیابی تطبیقی | `brain/eval.py`, `brain/api.py`, `tests/brain/test_brain_eval.py` | ۱۰ مورد استاندارد (عمومی، برنامه‌نویسی، پژوهش، استدلال، چندمرحله‌ای، حساسِ مشروع، ابزارمحور، تخصصی) با اجرای واقعی دو حالت baseline/brain و ثبت معیارها در `brain_eval_results`. |
| APIهای مغز (بدون تغییر UI) | `backend/app/brain/api.py` (۱۰ route تحت `/api/brain`) | وضعیت، لیست/فعال‌سازی نسخه پرامپت، ویرایش لایه، تصمیمات، Overlay مدل، به‌روزرسانی قابلیت، موارد و اجرای ارزیابی، مقایسه before/after. |

## ۲) تفکیک واقعی محدودیت‌ها (مطابق مأموریت)

- **محدودیت مدل**: تنها با انتخاب مدل Open-weight / Fine-tuned / Abliterated / Steerable یا training وزن قابل تغییر است؛ System Prompt آن را حذف نمی‌کند.
- **محدودیت Provider**: فیلتر سمت سرور است؛ پرامپت بر آن اثری ندارد. سیستم با تشخیص policy error، مدل/Provider جایگزین را امتحان می‌کند.
- **دستورالعمل و مجوز m-agent**: تنها لایه کاملاً تحت کنترل ما؛ بدون خودسانسوری بر موضوعات مشروع، در حالی که `check_permission`،redaction اسرید، purge و تأیید عملیات مخرب دست‌نخورده بماند.
- **SFT / DPO / KTO / Abliteration**: در این سندباکس (۲ CPU، ۱.۹ GiB RAM، بدون GPU و بدون وزن مدل) **اجرا و آموزش وزن‌ها نشده است**؛ ادعای انجام آن نادرست خواهد بود. آنچه واقعی است: مستندسازی فنی در `docs/BRAIN_VENICE_RESEARCH.md`، ثبت ویژگی‌های `training_method`/`open_weight`/`fine_tuned`/`abliterated` در رجیستری قابلیت، probe رفتار امتناع و صحت، و وزن‌دهی آن‌ها در Router.

## ۳) نتایج verification واقعی

- `pytest -q` (شامل ۱۴ تست مغز + تست‌های قبلی): **24 passed**
- `./scripts/e2e.sh`: **19/19 passed** (شامل اینترنت/ابزار/فال‌بک/.streaming)
- `./scripts/e2e-expansion.sh`: **13/13 passed** (SSH/GitHub/Deploy/Vision/Docs/Browser/Research/Diagnostics)
- `./scripts/doctor.sh`: **25 tables (25 physical), 28 agents, 128 tools**, backend imports OK
- migration 5 (`core_brain`) و ۲ جدول جدید (`brain_decisions`, `brain_eval_results`) و ستون `models.system_prompt` اعمال و تأیید شد.
- تجربه ارزیابی تطبیقی با Provider mock واقعی (HTTP): نرخ امتناع بی‌مورد حالت brain ≤ baseline و نرخ موفقیت brain ≥ baseline در سناریوی کنترل‌شده (جزئیات عددی در خروجی `POST /api/brain/eval/run` با Provider واقعی کاربر قابل اندازه‌گیری است؛ بدون Provider پیکربندی‌شده، اندازه‌گیری امتناع واقعی مدل ممکن نیست و سیستم صادقانه پیام «No enabled model configured» برمی‌گرداند).

## ۴) مسیر استفاده

1. از `/api/brain/status` و `/api/brain/prompts` برای مشاهده نسخه فعال و لایه‌ها استفاده کنید.
2. هر مدل را می‌توان با `/api/brain/models/capabilities` (مثلاً `refusal_rate`, `reasoning`, `coding`, `open_weight`, `speed_tier`, `cost_tier`) و `/api/brain/models/overlay` (System Prompt اختصاصی) پیکربندی کرد.
3. `POST /api/brain/eval/run` ارزیابی before/after را با مدل‌های واقعی کاربر اجرا و ذخیره می‌کند؛ `GET /api/brain/eval/compare` مقایسه را نمایش می‌دهد.
4. برای کاهش پایدار امتناع، یک مدل Open-weight / Fine-tuned / Abliterated (مانند مدل‌های uncensored Venice از طریق `/api/providers`) اضافه و قابلیت‌های آن را ثبت کنید؛ پرامپت به‌تنهایی محدودیت مدل یا Provider را برنمی‌دارد.
