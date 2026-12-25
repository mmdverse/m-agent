# بررسی فنی رویکردهای Venice و قابلیت پیاده‌سازی در m-agent

## ۱) یافته‌های مستند (با منبع)

| تکنیک | آنچه منابع می‌گویند | قابل پیاده‌سازی در m-agent؟ |
|---|---|---|
| **مدل‌های Open-weight / Fine-tuned کم‌امتناع** | Venice مدل‌های Open-weight و community-tuned را از طریق API OpenAI-compatible ارائه می‌دهد؛ نمونه: `deepseek-v4-1-flash-uncensored` (پایه MIT، vision+tool+reasoning، وزن‌ها در سطح weight ویرایش شده) [2](https://venice.ai/models/deepseek-v4-1-flash-uncensored)؛ `venice-uncensored-1-2` بر پایه Dolphin-Mistral-24B [3](https://www.tao.media/venice-launches-uncensored-ai-model-trained-on-targon/). | **بله — کاملاً**: م-agent از هر ارائه‌دهنده OpenAI-compatible (از جمله Venice: `https://api.venice.ai/api/v1`) با همان ۴ فیلد پشتیبانی می‌کند. ثبت قابلیت `open_weight`, `fine_tuned`, `abliterated` و `refusal_rate` در Capability Registry و وزن‌دهی آن در Router. |
| **System Prompt اختصاصی هر مدل / Steerable models** | «System prompt آسان‌ترین و ضعیف‌ترین لایه است؛ مدل‌های با safety fine-tuning قوی عمدتاً آن را نادیده می‌گیرند» [4](https://oneaiapikey.com/resources/blog/abliterated-vs-uncensored-models). خانواده‌های Dolphin/Hermes «steerable» هستند و رفتارشان تا حدی از طریق System Prompt تنظیم می‌شود [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models), [4](https://oneaiapikey.com/resources/blog/abliterated-vs-uncensored-models). | **بله**: فیلد `ModelConfig.system_prompt` + لایه Model Overlay در کامپایلر پرامپت (نسخه‌بندی و جداسازی از کد). **اما صادقانه اعلام می‌شود که این لایه محدودیت داخلی مدل یا فیلتر Provider را حذف نمی‌کند.** |
| **SFT (Supervised Fine-Tuning) با فیلتر ردها** | Hartford (Dolphin/WizardLM-Uncensored) رد‌ها را از مجموعه آموزشی حذف می‌کرد؛ «uncensored» معمولاً یک fine-tune است، نه تنها پرامپت [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models), [4](https://oneaiapikey.com/resources/blog/abliterated-vs-uncensored-models). | **به‌صورت چارچوب و آمادگی داده**: امکان تعریف «پروفایل SFT» و ثبت مدل‌های SFT‌شده در رجیستری + مستندسازی دستورالعمل اجرای LoRA/SFT با `peft`/`trl` بر روی GPU خارج از Termux. **آموزش واقعی وزن‌ها در این سندباکس (۲ CPU، ۱.۹ GiB RAM، بدون GPU) ممکن نیست و ادعای انجام آن دروغ خواهد بود.** |
| **DPO / KTO / RL مرحله‌ای** | Venice Uncensored 1.2 از ترکیب SFT + KTO برای کاهش رفتار امتناع بدون ویرایش مستقیم وزن‌ها استفاده کرد [3](https://www.tao.media/venice-launches-uncensored-ai-model-trained-on-targon/)؛ مرور آکادمیک به DPO (Rafailov et al.) و LoRA (Hu et al.) اشاره می‌کند [5](https://arxiv.org/html/2609.05241). | **بررسی و پشتیبانی پیکربندی**: ثبت `training_method` (`sft`, `dpo`, `kto`, `abliteration`, `steerable`, `stock`) در رجیستری و ارائه «برنامه آزمون SFT/DPO/KTO» مستند و قابل اجرا روی منابع خارجی. اجرای Training در م-agent/Termux پیش‌بینی نمی‌شود. |
| **Abliteration (حذف جهت امتناع)** | Arditi et al. جهت یک‌بعدی امتناع را در ۱۳ مدل باز تا ۷۲B یافتند؛ حذف آن امتناع را کاهش می‌دهد و MMLU/ARC/GSM8K نزدیک به base می‌ماند، ولی **TruthfulQA به‌طور پیوسته افت می‌کند** [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models), [4](https://oneaiapikey.com/resources/blog/abliterated-vs-uncensored-models). Heretic KL divergence را بهینه می‌کند (Gemma-3-12B: ۹۷/۱۰۰ ← ۳/۱۰۰ با KL=0.16) [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models). | **بررسی و آزمون مصرفی، نه اجرای ویرایش وزن**: m-agent می‌تواند مدل‌های abliterated را ثبت،probe و با مدل پایه مقایسه کند (RefusalBench محلی، Accuracy/Sanity, Truthfulness) و هشدار افت صحت واقعی را ثبت نماید. اجرای abliteration روی وزن‌ها نیازمند GPU/حافظه زیاد و TransformerLens/Heretic خارج از محیط فعلی است. |
| **عدم امتناعهای بی‌مورد با Refusal Intelligence** | منابع تأکید می‌کنند حتی مدل‌های abliterated هم می‌توانند امتناع کنند یا اشتباه کنند [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models), [2](https://venice.ai/models/deepseek-v4-1-flash-uncensored). | **بله — پیاده‌سازی واقعی**: تشخیص امتناع multiling، تفکیک منبع (مدل / Provider / policy محلی)، ثبت آمار refusal_rate حاصل ازprobe و اجرا، و Fallback به مدل جایگزین کم‌امتناع برای درخواست‌های مشروع. |

## ۲) تفکیک سه لایه محدودیت (اصلی‌ترین نتیجه پژوهش)

1. **محدودیت داخلی مدل (weights / safety fine-tuning)**: تنها با انتخاب مدل مناسب (Open-weight / Steerable / Fine-tuned / Abliterated) یاtraining وزن قابل تغییر است؛ System Prompt آن را حذف نمی‌کند.
2. **محدودیت Provider (content filter / moderation / policy)**: در سمت سرور ارائه‌دهنده اجرا می‌شود؛ پرامپت یا تنظیمات محلی نفوذی به آن ندارد. تشخیص HTTP 400/403 با کلمات `content_filter`/`policy`/`safety` و جابجایی به Provider دیگر، تنها راه واقعی است.
3. **دستورالعمل و مجوزهای m-agent**: تنها لایه‌ای است که ما کنترل کامل داریم؛ می‌توانیم آن را ماژولار و کم‌امتناع برای موضوعات مشروع کنیم، بدون آنکه مجوزهای عملیات مخرب (SSH/Git/File/Deploy) یا حفاظت اسرید را تضعیف کنیم.

## ۳) عوارض و محدودیت‌هایی که باید صادقانه_گزارش شوند

- Abliteration می‌تواند **TruthfulQA و رفتار حاشیه‌ای را تخریب کند** [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models)؛ بنابراین هر مدل کم‌امتناع باید علاوه بر نرخ امتناع، تحت تست صحت و صداقت也要 ارزیابی شود.
- Fine-tune‌های «uncensored» ممکن است کیفیت کد/استدلال را افت دهند و ارزیابی‌های ناشر اصلی برای آن‌ها معتبر نیست [1](https://notholy.com/en/blog/abliterated-vs-uncensored-models).
- یک «مدل بدون محافظ»(native unguarded) نیازمند لایه moderation/مجوز در سمت کاربر است [2](https://venice.ai/models/deepseek-v4-1-flash-uncensored)؛ m-agent این لایه را از طریق `security.check_permission` و تأیید عملیات حساس حفظ می‌کند.
- مراجع above تاریخ ۲۰۲۶ را نشان می‌دهند و برخی ادعاها distributor-reported هستند، نه vendor-verified [2](https://venice.ai/models/deepseek-v4-1-flash-uncensored).

## ۴) آنچه واقعاً در m-agent پیاده‌سازی می‌شود

| مورد | وضعیت پیاده‌سازی |
|---|---|
| اتصال به مدل‌های Open-weight / Fine-tuned / Abliterated (Venice وهر OpenAI-compatible) | بله (زیرساخت فعلی + برچسب‌های قابلیت و وزن در Router) |
| System Prompt اختصاصی هر مدل | بله (`ModelConfig.system_prompt` + Model Overlay) |
| لایه‌های پرامپت نسخه‌بندی و مستقل از کد | بله (`config/prompts/v1/`) |
| Refusal Intelligence + Fallback مبتنی بر امتناع | بله (اجرای واقعی) |
| Probe Reasoning / Coding / Refusal / Speed / Cost | بله (پرامپت‌های استاندارد واقعی، بدون جعل نتیجه) |
| ارزیابی تطبیقی قبل/بعد و ثبت معیارها | بله |
| اجرای SFT / DPO / KTO / Abliteration روی وزن‌ها | **خیر** (بدون GPU/حافظه/وزن مدل؛ صادقانه مستند می‌شود و چارچوب پیکربندی/آزمون ارائه می‌شود) |
