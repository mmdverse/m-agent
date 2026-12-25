# گزارش نهایی گسترش م-agent (ULTIMATE CAPABILITY EXPANSION)

تاریخ: 2026-12-25 — مبنا: `/home/user/uploads/m-agent.md` (۲۴۲۲ خط) و پیاده‌سازی قبلی بدون بازنویسی مجدد.
محیط اجرا: Debian 13 x86_64 / Python 3.13.18 / Node v20.20.2 / ۲ CPU / ۱.۹ GiB RAM / ۲۰ GiBdisk. (Termux/ARM64 در این سندباکس موجود نیست؛ سازگاری و محدودیت‌ها صادقانه ثبت شده است.)

## ۱) ویژگی‌های پیاده‌سازی‌شده (واقعی، بدون mock در محصول)

| حوزه | قابلیت واقعی |
|---|---|
| گفتگو-محور و اسرید | استخراج خودکار IP/Username/Password/Port/Private Key/Passphrase/GitHub Token از متن چت، جایگزینی با مرجع مبهم `ref:cred::<run>::<kind>`، جداسازی کامل از DB task text، план، پرامپت‌های مدل، WebSocket، لاگ و رابط کاربری؛ پاک‌سازی خودکار بعد از اتمام/توقف/انقضای TTL؛ ذخیره دائمی تنها با درخواست صریح (`confirm_save=true`). |
| SSH Agent & Remote Terminal | Paramiko واقعی: Password/Key/Passphrase/Port/Timeout/Retries، چند نشست همزمان، اجرای دستور لینوکس با Exit Code و تاریخچه ماسک‌شده، SFTP آپلود/دانلود/لیست، CPU/RAM/Disk/OS، پروسه‌ها، پورت‌ها، journalctl/tail، systemd، Nginx، reconnect پس از disconnect. |
| GitHub Agent | احراز هویت REST با Token، لیست/ایجاد ریپو، PR، Actions، وضعیت/دیف/لاگ/برنچ، Commit، Push، Clone، Pull؛ اسکن پیش از Push برای `.env`، کلیدها و الگوهای حساس و جلوگیری از ارسال فایل‌های محافظت‌شده. |
| Deployment Engine | تشخیص فریم‌ورک/رانتایم (Node/Python/Static/Docker)، انتقال SFTP، نصب وابستگی‌ها، systemd/Nginx در صورت درخواست، Health Check HTTP واقعی، لاگ مرحله‌ای زنده، بازگشت به رلیز قبلی با سوئیچ symlink و تاریخچه استقرار. |
| Multimodal / Vision | پردازش واقعی PNG/JPG/JPEG/WebP با Pillow (resize/compress/tiling)، مسیریابی به مدل دارای `image_input` تأییدشده از Capability Registry، خطای صادقانه در نبود مدل Vision، بدون نتیجه ساختگی. |
| Vision → OCR / Screenshot-to-Code | OCR با Tesseract در صورت نصب یا مدل Vision؛ استخراج مشخصات ساختاریافته UI، تولید HTML/CSS/ui-spec.json واقعی، مقایسه پیکسلی واقعی با Pillow، حلقه بازخورد با سقف تکرار و زمان مشخص و بیان صریح محدودیت در نبود Chromium (هیچ ادعای «pixel perfect» بدون مقایسه واقعی). |
| Document Intelligence | خواندن واقعی PDF/DOCX/XLSX/PPTX/CSV/TXT با ارجاع Page/Slide/Sheet/Line، جداول، استخراج حقایق، جستجو، مقایسه diff، خلاصه مبتنی بر مدل یا extractive صادقانه، ویرایش DOCX/XLSX، ساخت XLSX. |
| Audio / Video | تشخیص واقعی ffprobe/ffmpeg/espeak و قابلیت audio_input مدل، متادیتا، فریم‌ها، زیرنویس، رونویسی از طریق مدل سازگار، TTS محلی یا_provider؛ در نبود باینری‌ها خطای صادقانه. |
| Browser Automation | ناوبری HTTP واقعی، History back/forward، بررسی لینک/فرم، ارسال فرم GET/POST و multipart، دانلود، اندازه‌گیری TTFB/حجم/تأخیر، تشخیص واقعی Playwright/Chromium و گزارش محدودیت در نبود آن. |
| Research Engine | برنامه‌ریزی چندپرسشی، جستجو و باز کردن صفحات واقعی، امتیازدهی منابع، تشخیص تعارض احتمالی ارقام/تاریخ، گزارش مفسر با citations و یادآوری «محتوای وب غیرقابل اعتماد است». |
| Project Intelligence | تحلیل ساختار/فریم‌ورک/وابستگی‌ها/اندازه فایل‌ها/TODO/git/test/اسکن اسرار و امتیاز سلامت، به‌همراه جداسازی کامل پروژه‌ها. |
| Self-Diagnostics & Recovery | ۲۰ بررسی واقعی (backend, frontend, DB, providers, models, agents, tools, MCP, browser, internet, memory, SSH, GitHub, deployment, task_queue, CPU/RAM/disk, logs, multimodal) + بازیابی مجاز (مهاجرت DB، چرخش لاگ/پاک‌سازی cache، اتصال مجدد MCP، `npm run build` برای frontend) و بررسی مجدد. |
| Model Capability Registry | Probe واقعی Vision/Tool-calling/Streaming Against Provider و ذخیره `verified` در مدل + ادغام با Model Router (`require_image_input`, `require_audio_input`). |
| Operation Monitor | `/api/operations` زنده شامل اجراهایactive، Stop، نشست‌های SSH، تعداد استقرارها، فراداده اسرید ماسک‌شده و لاگ‌ها + به‌روزرسانی زنده WebSocket. |

## ۲) فایل‌های تغییر یافته / افزوده‌شده

**جدید (Backend):**
`core/credentials.py`؛ `infra/{ssh,git,deploy}.py`؛ `providers/capabilities.py`؛ `multimodal/{engine,documents,media,ui_reconstruct}.py`؛ `research/engine.py`؛ `projects/intelligence.py`؛ `monitoring/diagnostics.py`؛ `tools/expansion.py`؛ `api/expansion.py`؛ `config/git_askpass.py`.

**تغییر یافته (Backend):**
`database/{models,migrations}.py` (جداول `Connection`, `Deployment`, `MediaAsset` + مهاجرت ۳–۴، مجموع ۲۳ جدول)؛
`core/{config,events,security}.py`؛ `agent/{registry,planner,executor,orchestrator,recovery,verifier}.py`؛
`tools/registry.py`؛ `router/model_router.py`؛ `terminal/executor.py`؛ `browser/adapter.py`؛ `api/{app,conversations,browser}.py`؛
`requirements.txt` و `requirements-termux.txt`.

**جدید/تغییر یافته (Frontend، تک‌رنگ لوکس، RTL/LTR، بدون منابع خارجی):**
`pages/{OperationsPage,InfrastructurePage,StudioPage,DiagnosticsPage}.tsx` (جدید)؛
`app/App.tsx`, `components/Sidebar.tsx`, `services/i18n.ts`, `stores/AppContext.tsx`, `types/index.ts`, `pages/ChatPage.tsx`.

**اسکریپت/تست/مستندات:**
`scripts/{doctor,e2e-expansion}.sh`؛ `tests/e2e/{acceptance_expansion.py,test_acceptance_expansion.py,e2e_flow.py}`؛ `tests/unit/test_core.py`؛ `docs/EXPANSION_REPORT.md`.

## ۳) عامل‌ها (Agents): ۱۵ ← ۲۸

حفظ‌شده بدون حذف: `main, planner, research, browser, coding, terminal, file, mcp, skills, memory, verifier, debugger, security, workflow, system` (فهرست ابزارهای عامل‌های موجود به‌صورتافزایشی گسترش یافت).

۱۳ عامل تخصصی جدید:
`ssh_agent`, `github_agent`, `deployment_agent`, `credentials_agent`, `vision_agent`, `ocr_agent`, `ui_reconstruction_agent`, `document_agent`, `media_agent`, `browser_automation_agent`, `project_intelligence_agent`, `diagnostics_agent`, `capability_registry_agent`.

## ۴) ابزارها (Tools): ۶۱ ← ۱۲۸

دسته‌های جدید: `ssh` (۱۵), `github` (۱۵), `deploy` (۵), `credentials` (۲), `multimodal` (۷), `documents` (۱۰), `media` (۶), `research` (۱), `project` (۲), `diagnostics` (۱), `capabilities` (۲) و ۲ ابزار گسترش مرورگر (`browser_submit_form`, `browser_performance`). تمامی ابزارها دارای permission، timeout، input_schema و اجرای واقعی بک‌اند هستند.

## ۵) APIها و وابستگی‌ها

**APIهای جدید (حدود ۵۷ مسیر تحت `/api`):**
`/credentials/{status,issue}`، `/connections`، `/ssh/{sessions,connect,exec,disconnect,reconnect,system,processes,ports,history,upload,download}`،
`/github/{whoami,repos,pr,actions}`، `/git/{status,scan-secrets,commit,push,clone,pull}`،
`/deploy/{detect,health}`, `/deploy`, `/deploy/{id}/rollback`،
`/multimodal/{media,capabilities,ingest,vision,ocr,ui-reconstruct,image-compare}`،
`/documents/{read,tables,search,facts,summarize,compare,write-xlsx,edit-docx,edit-xlsx}`،
`/media/{capabilities,probe,frames,transcribe,tts}`، `/research`، `/intelligence`, `/intelligence/all`،
`/diagnostics`, `/diagnostics/recover`, `/capabilities`, `/capabilities/probe/{id}`, `/operations`, `/operations/{run_id}/stop`.

**وابستگی‌های پایتونی افزوده:** `paramiko`, `pypdf`, `python-pptx`, `pytesseract`, `Pillow` (در هر دو requirements برابر). از پیش موجود: `python-docx`, `openpyxl`, `reportlab`, `httpx`, `mcp`, `ddgs`, `psutil`, `websockets`, `pyyaml`.
**متغیر محیطی اختیاری:** `M_AGENT_GITHUB_API` (پیش‌فرض `https://api.github.com`) برای اتصال به GitHub Enterprise/محیط آزمون.

## ۶) تست‌های اجراشده (اجرای واقعی)

| مجموعه | نتیجه |
|---|---|
| `.venv/bin/pytest -q` (واحد + یکپارچه) | **10 passed** |
| `./scripts/e2e.sh` (۱۹ سناریوی End-to-End زنده) | **19/19 passed** |
| `./scripts/e2e-expansion.sh` (۱۳ سناریوی پذیرش واقعی) | **13/13 passed** |
| `./scripts/doctor.sh` | OK — ۲۳ جدول، ۲۸ عامل، ۱۲۸ ابزار، Frontend build OK |
| `/api/diagnostics` زنده | **healthy 20/20** |

جزئیات سناریوهای پذیرش گسترش (`tests/e2e/acceptance_expansion.py`) با سرورهای واقعی پروتکلی (Paramiko SSH+SFTP، REST GitHub-compatible، HTTP Health، OpenAI-compatible Vision/Audio، Git bare remote):
1. چت ← استخراج اسرید ← SSH connect + `uname -a`، عدم نشت اسرید به DB/plan/result/timeline و پاک‌سازی؛
2. نشست SSH، دستور واقعی، SFTP آپلود/دانلود، disconnect و reconnect؛
3. GitHub whoami/repos/create/PR/Actions + commit/push واقعی به remote bare، تأیید HEAD، مسدود شدن Push هنگام وجود `.env` محافظت‌نشده؛
4. استقرار: تشخیص، انتقال SFTP، Health Check HTTP 200، بازگشت به رلیز قبلی؛
5. Vision image→model→تشخیص ابعاد/متن + OCR + Capability Probe؛
6. Screenshot-to-Code: مرجع →spec← HTML/CSS واقعی + مقایسه پیکسلی واقعی + گزارش صادقانه نبود Chromium؛
7. Document: PDF (۲ صفحه + ارجاع صفحه)، DOCX (جدول + ویرایش)، XLSX (ساخت/ویرایش/جدول)، PPTX، compare، OCR؛
8. Audio/Video: محدودیت صادقانه ffmpeg + رونویسی واقعی با مدل audio؛
9. Browser: navigate/inspect/submit_form/performance/download + محدودیت صادقانه screenshot؛
10. Research با منابع وreport + Project Intelligence؛
11. تزریق خطا (حذف `frontend/dist/index.html`) ← تشخیص علت ← بازیابی مجاز `npm run build` ← بررسی مجدد سالم؛
12. گردش کاری ترکیبی GitHub+SSH+health از یک پیام چت بدون ذخیره دائمی اسرید؛
13. Operation Monitor زنده با اسرید ماسک‌شده.

**تست‌های ناموفق نهایی:** **۰**. (خطاهایی که در حین توسعه توسط تست‌های واقعی کشف شدند — از جمله تفکیک `ref:cred::`، مسیریابی ابزارهای sync/async، امنیت Push، صفحه‌بندی جستجوی PDF، `_tab` مرورگر، مسیرهایISSUE credential و reconnect — همگی برطرف و مجدداً تأیید شدند.)

## ۷) محدودیت‌های باقی‌مانده (صادقانه)

- **Termux / Android:** این محیط sandbox بر روی Debian x86_64 است؛ اجرای واقعی Termux/ARM64 و اجرای پس‌زمینه مداوم اندروید اینجا قابل تأیید نیست. نصب `paramiko/pillow/...` در `.venv` جداگانه انجام می‌شود و به Python سراسری دست نمی‌زند.
- **باینری‌های خارجی موجود نیستند:** `sshpass` (با Paramiko جایگزین شد)، `nginx`, `docker`, `tesseract` (OCR به مدل Vision یا استخراج متن بومی وابسته است)، `ffmpeg`/`ffprobe` (فریم/زیرنویس/متادیتا ویدیو در دسترس نیست)، `pdftotext`/`pdftoppm`/`libreoffice` (با pypdf/python-docx/openpyxl/python-pptx جایگزین شدند)، `chromium`/`playwright` (گرفتن اسکرین‌شات واقعی مرورگر و حلقه مقایسه بصری کامل غیرفعال و صادقانه گزارش می‌شود).
- **پشتیبانی واقعی ارائه‌دهندگان:** مدل‌ها تنها زمانی مسیر Vision/Audio می‌گیرند که ارائه‌دهنده واقعاً از آن پشتیبانی کند و Probe آن را تأیید کند؛ بدون مدل تأییدشده،خطای شفاف برگردانده می‌شود.
- **استقرار واقعی روی سرور اختصاصی:** systemd/Nginx تنها زمانی اجرا می‌شوند که سرور مقصد واقعاً این سرویس‌ها را داشته باشد؛ در محیط آزمون، هماهنگی بدون systemd/Nginx تنها با Health Check و Rollback واقعی تأیید شد.
- **Destructive operations:** حذف فایل، Push/بازنویسی و بازیابی‌های خطرناک هنوز نیازمند مجوز صریح هستند و به‌صورت خودکار نادیده گرفته نمی‌شوند.

## ۸) نحوه استفاده از گفتگو (Chat-first)

> نکته: اسرید تنها در حافظه موقت بک‌اند نگهداری می‌شوند و پس از اتمام کار پاک می‌شوند. برای ذخیره دائمی، صریحاً بنویسید «ذخیره دائمی اتصال».

| قابلیت | نمونه پیام در چت |
|---|---|
| SSH + اجرای دستور | `IP: 192.168.1.10 Username: root Password: ... Port: 22 با SSH وارد شو و uname -a را اجرا کن` |
| SSH + دیپلوی | `IP: ... Username: ... Password: ... با SSH وارد شو و پروژه projects/web رو دیپلوی کن و وضعیت سلامت را بررسی کن` |
| GitHub Push | `GitHub token: ghp_... پروژه acceptance-git رو commit و Push کن` |
| گردش ترکیبی | `IP: ... Username: ... Password: ... GitHub token: ghp_... SSH وارد شو، دیپلوی کن، پروژه رو Push کن و وضعیت سلامت رو بررسی کن` |
| Vision / OCR | فایل تصویر را ضمیمه کنید: `این تصویر را تحلیل کن` / `متن این تصویر را OCR کن` |
| Screenshot-to-Code | تصویر مرجع را ضمیمه کنید: `از این تصویر رابط بساز و با هم مقایسه کن` |
| اسناد | فایل PDF/DOCX/XLSX/PPTX/CSV را ضمیمه کنید: `جدول‌ها و خلاصه این سند رو با ارجاع صفحه بده` |
| صوت/ویدیو | فایل صوتی/ویدیویی ضمیمه + `رونویسی کن` / `فریم‌ها را استخراج کن` |
| Research | `درباره ... تحقیق چندمنبعی کن و منابع و تعارض‌ها را با citation بده` |
| هوش پروژه | `سلامت پروژه projects/myapp رو تحلیل کن` |
| Diagnostics | `خودآزمایی کامل انجام بده و بازیابی مجاز کن` |
| Model Capability | `قابلیت‌های مدل‌ها را فهرست کن` / `مدل ... را Probe کن` |

رابط کاربری: تب‌های **گفتگو، پایش عملیات، زیرساخت، چندرسانه‌ای، تشخیص و قابلیت‌ها** به‌همراه تب‌های قبلی (پروژه‌ها، عامل‌ها، ارائه‌دهندگان، مرورگر، MCP، مهارت‌ها، فایل‌ها، حافظه، تنظیمات) همگی به بک‌اند واقعی متصل‌اند.
