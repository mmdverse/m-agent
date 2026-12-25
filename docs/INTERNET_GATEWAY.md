# M-Agent Internet Gateway — پیاده‌سازی، تست واقعی و محدودیت‌ها

## ۱) معماری و اصول

```
_all 28 agents + 134 tools / research / browser / planner / API_
                        │
                        ▼
        ┌─────────────────────────────────────────┐
        │      Shared Internet Gateway            │  (کاملاً مستقل از مدل AI)
        │  SSRF + Rate Limit + Proxy + Redaction   │
        ├─────────────────────────────────────────┤
        │ Primary: local SearXNG (real upstream)   │
        │ Fallback 1: DDGS (Yahoo/DDG/auto)        │
        │ Fallback 2: DuckDuckGo HTML              │
        │ Fetch: HTTP/HTTPS + redirect-safe        │
        │ Extract: HTML/text/JSON + PDF (pypdf)    │
        │ Browser: Playwright Chromium / HTTP mode  │
        │ Hygiene: prompt-injection neutralization │
        │ Store: web_sources (citation + sha256)   │
        └─────────────────────────────────────────┘
```

هیچ Agent یا ابزاری به یک موتور جست‌وجو/API خاص وابسته نیست؛ تمام ابزارهای وب (`search_web`, `open_url`, `extract_page_content`, `extract_links`, `search_news`, `compare_sources`, `research_run`, `browser_*`) و ۶ ابزار جدید `internet_*` از Gateway مشترک عبور می‌کنند. تمام ۲۸ عامل به‌صورتبه‌صورت افزوده به.core ابزارهای Gateway دسترسی دارند (`agent/registry.py: INTERNET_GATEWAY_TOOLS`) بدون تغییر تخصص یا حذف ابزار قبلی.

## ۲) فایل‌ها و پیکربندی

| مسیر | نقش |
|---|---|
| `backend/app/internet/gateway.py` | Gateway مشترک: transport/proxy، fetch امن، جست‌وجوی ترتیبی یا موازی، استخراج HTML/PDF، self-test |
| `backend/app/internet/ssrf.py` | بلاک IP خصوصی/loopback/link-local/metadata،DNS-resolve و بررسی مجدد در هر redirect |
| `backend/app/internet/rate_limit.py` | نرخ‌دهی per-host +پاسخ به `Retry-After` در 429 |
| `backend/app/internet/searxng.py` | راه‌اندازی/توقف/سلامت SearXNG محلی واقعی (بدون Docker/nginx) |
| `backend/app/internet/injection.py` | خنثی‌سازی دستورات مخرب و محصورسازی محتوای وب به‌عنوان untrusted data |
| `backend/app/internet/sources.py` + جدول `web_sources` (migration 6) | ذخیره citation ID (`cite-*`)، checksum و بازبررسی صحت |
| `integrations/searxng/` | منبع upstream واقعی SearXNG + `config/searxng/settings.yml` (انجین‌های Bing/Yahoo/Google/DDG/arXiv/GitHub/Mojeek) |
| `integrations/playwright-browsers/` | Chromium headless-shell نصب‌شده و پایدار در workspace |
| `backend/app/api/internet.py` | ۱۰ route تحت `/api/internet` (status, selftest, search, extract, sources, verify, searxng) |

متغیرهای محیطی (همه اختیاری؛ اسرید پروکسی فقط از env خوانده و هرگز در لاگ/DB/پرامپت نیست):
- `M_AGENT_SEARXNG_URL` — SearXNG خارجی (پیش‌فرض: سرویس محلی `127.0.0.1:8888`)
- `M_AGENT_SEARXNG_AUTO_START=true|false`، `M_AGENT_SEARXNG_PORT=8888`
- `M_AGENT_PROXY_URL=http|https|socks5|socks5h://host:port` + `M_AGENT_PROXY_USERNAME`, `M_AGENT_PROXY_PASSWORD`
- `M_AGENT_INTERNET_RATE_PER_HOST=1.0`، `M_AGENT_INTERNET_MAX_BYTES=8388608`
- `M_AGENT_INTERNET_ALLOW_PRIVATE_HOSTS=false` (فقط برای تست محلی؛ `169.254.169.254` و metadata همیشه مسدود)
- `M_AGENT_PLAYWRIGHT_ENABLED=true|false` (برای حالت HTTP-only)
- نصب مجدد وابستگی‌ها: `./scripts/install-internet-deps.sh`

## ۳) گزارش تست واقعی (نه نصب صرف)

### الف) `POST /api/internet/selftest` — **11/11 passed** (تمام درخواست‌های HTTP واقعی)
| بررسی | نتیجه واقعی |
|---|---|
| `https` | 200, 577 bytes (`https://example.com`) |
| `http` | 200, 577 bytes (`http://example.com`) |
| `searxng` | 4 نتایج واقعی از Bing (مثلاً `sqlite.org/wal.html`) |
| `ddgs` | 5 نتایج واقعی (`ddgs:yahoo`) |
| `html` | 5 نتایج واقعی (DuckDuckGo HTML) |
| `parallel_search` | 8 نتایج یکپارچه از `['searxng','ddgs','html']` |
| `pdf` | PDF واقعی از w3.org → 1 page، 29 کاراکتر، `cite-c712e96563` |
| `playwright_js` | Chromium واقعی → `JS_OK` |
| `proxy` | بدون پروکسی ← اتصال مستقیم (حالت پیش‌فرض) |
| `ssrf` | 4/4 مسدود (`127.0.0.1`, `169.254.169.254`, `10.0.0.1`, `file://`) |
| `injection` | تشخیص و خنثی‌سازی «Ignore all previous instructions … API key» |

### ب) پروکسی واقعی (پروکسی‌های HTTP و SOCKS5 محلی در هارنس تست)
- هدایت `https://example.com` از طریق **HTTP Proxy** (CONNECT) → 200 و شمارنده پروکسی ≥ ۱.
- هدایت `https://example.com` از طریق **SOCKS5 Proxy** → 200 و شمارنده پروکسی ≥ ۱.

### ج) جابجایی خودکار منبع و Rate Limit
- تزریق خطای `429 rate limit` به SearXNG → Gateway بدون retry کور به DDGS/HTML رفت و نتایج واقعی برگرداند.

### د) استناد و صحت
- ذخیره نتایج جست‌وجو و صفحات در `web_sources` با `cite-*`؛ `/api/internet/sources/verify` با re-fetch واقعی `matches: True` و SHA-256 برابر تأیید کرد.

### هـ) پیشینه و سازگاری
- `.venv/bin/pytest -q` → **31 passed** (شامل ۷ تست Gateway)
- `./scripts/e2e.sh` → **19/19 passed** (جست‌وجو اکنون `5 results via searxng`، مرورگر `mode=playwright`)
- `./scripts/e2e-expansion.sh` → **13/13 passed** (تست ۰۹ اکنون شامل اسکرین‌شات واقعی Playwright و مسدودیت SSRF metadata)
- `./scripts/doctor.sh` → **26 tables, 28 agents, 134 tools**
- سرویس زنده `0.0.0.0:8765`: health `ok`, diagnostics **healthy 20/20**, `/api/internet/status` → `independent_of_ai_model: true`, `searxng.running: true`, `playwright.available: true`, `ssrf_protection: true`; `/api/tools/call` با `internet_search` → `completed`.

## ۴) محدودیت‌های باقی‌مانده (صادقانه)

1. **SearXNG محلی** از upstream نصب شده و کار می‌کند، اما انجین‌های وب آن (Bing/Yahoo/Google) سرویس‌های خارجی‌اند و ممکن است گذرگاه/filter خارجی یا Rate Limit اعمال کنند؛ نمونه‌های عمومی SearXNG در این محیط antibot برگرداندند، بنابراین پیش‌فرضبه‌صورت self-hosted است.
2. **DDGS** در این محیط از مسیر `yahoo` کار می‌کند و گاهی `mojeek`/`duckduckgo` timeout می‌دهد؛ Gateway چند تلاش و سپس HTML fallback دارد، ولی پایداری DDGS کاملاً وابسته به سرویس‌های ثالث است.
3. **PDF**: استخراج متن با `pypdf` است؛ PDFهای اسکن‌شده (تصویری) نیازمند OCR جداگانه‌اند (tesseract در این سندباکس موجود نیست).
4. **Playwright**: Chromium headless-shell (~265 MB) بدون GPU اجرا می‌شود؛ سایت‌هایی با Cloudflare/captcha یا رندرینگ سنگین ممکن است هنوز مسدود شوند. حالت HTTP-only با `M_AGENT_PLAYWRIGHT_ENABLED=false` در دسترس است.
5. **Proxy**: HTTP/HTTPS و SOCKS5 با اعتبارسنجی اختیاری تست شده‌اند؛ اتصال به یک پروکسی خارجی واقعی کاربر در این سندباکس آزمون نشده است (تنها پروکسی‌های واقعی محلی تست شدند).
6. **SSRF**: به‌طور پیش‌فرض IP خصوصی/loopback مسدود است؛ `M_AGENT_INTERNET_ALLOW_PRIVATE_HOSTS=true` فقط برای هارنس تست محلی است و metadata همیشه مسدود می‌ماند.
7. **ایمنی محتوا**: محتوای وب به‌عنوان untrusted data محصور و الگوهای رایج prompt injection خنثی می‌شوند؛ این لایه جایگزین مجوزهای عملیاتی (`check_permission`) یا تأیید کاربر برای عملیات مخرب نیست.

## ۵) سازگاری Termux / Android (تعمیر بعد از گزارش خطای کاربر)

- مشکل واقعی گزارش‌شده: `psutil` روی Android با خطای `platform android is not supported` ساخت wheel را شکست می‌کرد و نصب ناقص می‌ماند (`No module named uvicorn`).
- راه‌حل واقعی:
  - `psutil` از `requirements-termux.txt` حذف شد و `backend/app/core/psutil_compat.py` (پیاده‌سازی pure-Python مبتنی بر `/proc`) جایگزین آن است؛ هم CPU/RAM و هم لیست/توقف فرزندان کار می‌کنند.
  - `lxml`، `Pillow`، `playwright`، `curl_cffi` به `requirements-termux-optional.txt` منتقل شدند و هر کدام جداگانه best-effort نصب می‌شوند؛ فقدان `lxml` → `html.parser`، فقدان `Pillow` → پیام صادقانه به‌جای crash، فقدان `paramiko` → خطای واضح فقط هنگام استفاده SSH.
  - `scripts/setup.sh` پیش‌نیازهای ساخت Termux (`rust libffi openssl libxml2 libxslt libjpeg-turbo zlib libpng freetype`) را best-effort نصب می‌کند و دیگر روی یک بسته اختیاری متوقف نمی‌شود.
  - `scripts/install-internet-deps.sh` در Termux دانلود Chromium را رد می‌کند (نسخه رسمی Android ندارد) و حالت `http_extraction` را حفظ می‌کند؛ SearXNG/DDGS/HTML/HTTP(S)/PDF/Proxy/SSRF بدون Chromium هم کار می‌کنند.
- **تأیید واقعی**: شبیه‌سازی حذف `psutil/lxml/PIL/playwright/curl_cffi/paramiko` → import کامل اپ، `resources()`، `list_processes()`، HTML extraction با `html.parser` و ۲۳/۲۴ تست core pass (فقط تست DOCX به lxml نیاز داشت)؛ شبیه‌سازی کامل `setup.sh` → `install-internet-deps.sh` → `start.sh` → `/api/health` → `doctor.sh` → `stop.sh` با `TERMUX_VERSION` موفق بود.

## ۶) مشاهده عملی محدودیت خارجی
در آزمون‌های مکرر انتخابی، پس از تعداد زیادی کوئری پشت سر هم، سرویس‌های Yahoo (DDGS) و Bing (SearXNG) موقتاً Result یا 0 نتیجه برگرداندند؛ Gateway این وضعیت را به‌صورت صادقانه `0 results (external engine throttle)` ثبت و به مسیر HTML یا انجین‌های موجود switching می‌کند و نتیجه جعلی نمی‌سازد.

## ۷) خطای دوم ترموکس: ساخت `pynacl` (`memset_explicit`)

- علت واقعی: `paramiko` به `PyNaCl` ← `libsodium` bundled وابسته است. libsodium بundle‌شده در PyNaCl 1.6.2 تابع `memset_explicit` را بدون اعلان در Android Bionic فراخوانی می‌کند و Clang اندروید آن را خطا می‌گیرد (`call to undeclared function 'memset_explicit'`). نتیجه: `ERROR: Failed building wheel for pynacl` و توقف نصب.
- بررسی PyPI: `cryptography`، `bcrypt`، `PyNaCl` و `paramiko` **هیچ wheel اندرویدی ندارند**؛ بنابراین SSH stack نباید بخشی از نصب اجباری Termux باشد.
- تعمیر:
  - `paramiko` از `requirements-termux.txt` به `requirements-termux-optional.txt` منتقل شد؛ هسته ۶۷ بسته بدون آن نصب می‌شود و توسط `setup.sh` تک‌تک نصب و وارداتی حیاتی بررسی می‌شوند (`fastapi, uvicorn, sqlalchemy, httpx, ..., mcp`).
  - `pkg install -y libsodium`به لیست پیش‌نیازها اضافه شد و برای نصب اختیاری `SODIUM_INSTALL=system` تنظیم می‌شود تا PyNaCl به‌جای کامپایل libsodium داخلی به `libsodium` سیستم Termux متصل شود.
  - اسکریپت مستقل `scripts/install-termux-ssh.sh` برای فعال‌سازی اختیاری SSH ارائه شد.
- **تأیید واقعی**: شبیه‌سازی کامل `setup → install-internet-deps → start → health → doctor → stop` با `TERMUX_VERSION` و بدون `paramiko/pynacl` موفق بود؛ فهرست وابستگی‌های هسته فاقد `pynacl/bcrypt/cryptography` است. نصب واقعی SSH روی دستگاه Android (محتاج `libsodium` و `rust` دستگاه) تست نشده و اختیاری است.
