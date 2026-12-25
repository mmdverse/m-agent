# ممیزی زیرساخت اینترنت فعلی m-agent (پیش از تغییر)

## ۱) ساختار موجود و قابلیت‌هایی که باید حفظ شوند

| لایه | مسیر | وضعیت واقعی فعلی |
|---|---|---|
| جست‌وجو | `backend/app/search/engine.py`, `api/search.py` | سه backend: `ddgs`، `searxng`، `html`. ترتیب پیش‌فرض `ddgs → searxng → html`؛ `SEARXNG_URL` پیش‌فرض خالی است یعنی SearXNG عملاً غیرفعال است. DDGS در محیط فعلی غالباً به Mojeekگاه می‌رود و timeout می‌دهد؛ HTML fallback (DuckDuckGo HTML) کار می‌کند. |
| استخراج صفحه | `search.extract_page` | فقط HTML/text/json، **PDF را رد می‌کند** (`Unsupported content type`). بدون محافظ SSRF، بدون محدودیت حجم، بدون تشخیص prompt injection و بدون ذخیره منبع. |
| مرورگر | `backend/app/browser/adapter.py`, `api/browser.py` | حالت `http_extraction` با تب/تاریخچه/کوکی/فرم/دانلود/متریک؛ Playwright فقط در صورت نصب واقعی Chromium فعال می‌شود. در محیط فعلی `playwright_available=False` و Chromium وجود نداشت. |
| پژوهش و ابزارها | `research/engine.py`, `tools/registry.py`, `tools/expansion.py` | ابزارهای `search_web`, `search_news`, `open_url`, `extract_page_content`, `extract_links`, `compare_sources`, `browser_*`, `research_run` همگی به `search` / `browser` متصل‌اند. |
| امنیت و مجوز | `core/security.py`, `core/credentials.py` | `validate_base_url` فقط برای Base URL ارائه‌دهنده است و HTTP غیرلوکال را مسدود می‌کند؛ **برای URLهای وبِ کاربران/صفحات، SSRF validation وجود ندارد**.redaction اسرید در لاگ و ابزارها فعال است. |
| اسناد و مدل | `database/models.py` | جدولی برای ذخیره منابع، لینک‌ها، citation و صحت محتوا وجود ندارد. |
| پیکربندی | `core/config.py` | `SEARXNG_URL`، `ALLOW_INSECURE_HTTP`؛ **پروکسی HTTP/SOCKS5، rate limiting و مسیر Chromium پیکربندی نشده‌اند**. |

## ۲) شکاف‌های اصلی نسبت به مأموریت «اینترنت مستقل و چندمسیره»

1. SearXNG به‌عنوان جست‌وجوی اصلی عملیاتی نیست و DDGS وابسته به یک مسیر شکننده است.
2. جست‌وجوی موازی، جابجایی خودکار منبع براساس خطا/Rate Limit و مدیریت Rate Limit وجود ندارد.
3. دریافت PDF از URL و استخراج متن آن در Gateway وجود ندارد (فقط فایل محلی در `multimodal/documents.py`).
4. مرورگر واقعی JavaScript-heavy (Playwright/Chromium) نصب و فعال نبود.
5. پروکسی HTTP/SOCKS5 پشتیبانی نمی‌شد.
6. Gateways مشترکی که تمام Agentها از آن عبور کنند وجود ندارد؛ هر ابزار مستقیم به httpx متصل است.
7. حفظ منابع/لینک‌ها برای استناد و بررسی صحت (checksum + re-fetch) وجود ندارد.
8. حفاظت SSRF (پس از DNS و در هر redirect)، محدودیت حجم پاسخ، و خنثی‌سازی دستورات مخرب داخل صفحات وب (prompt injection) وجود ندارد.
9. اتصال اینترنت کاملاً مستقل از مدل AI است (نکته مثبت فعلی)، اما هیچ تست واقعی یکپارچه برای تمام مسیرها وجود ندارد.

## ۳) تصمیم معماری: «Internet Gateway» افزایشی

- یک سرویس_shared به‌نام `backend/app/internet/gateway.py` ساخته می‌شود که تمام ابزارها، `search.py`، `browser/adapter.py` و `research/engine.py` از آن عبور می‌کنند؛ **بدون حذف ابزار یا endpoint فعلی**.
- SearXNG واقعی از upstream (`integrations/searxng`) به‌صورت سرویس محلیخودکار managed اجرا می‌شود (بدون Docker/nginx) و به‌عنوان منبع اصلی، DDGS و DDG-HTML به‌عنوان جایگزین ثبت می‌شوند؛ امکان اتصال به SearXNG خارجی از طریق `M_AGENT_SEARXNG_URL`هم حفظ می‌شود.
- Playwright + Chromium headless-shell در مسیر پایدار `integrations/playwright-browsers` قرار می‌گیرد تا در اسنپ‌شات workspace باقی بماند.
- پروکسی از طریق `M_AGENT_PROXY_URL` (`http://`, `https://`, `socks5://`, `socks5h://`) با دوختن `httpx-socks` پشتیبانی می‌شود؛ اعتبارنامه پروکسی فقط از env خوانده و هرگز در لاگ/پرامپت/DB نمایش داده نمی‌شود.
- SSRF: اعتبارسنجی قبل و بعد از DNS و در هر redirect + بلاک IPهای خصوصی/loopback/metadata + محدودیت حجم + Rate Limit per-host +redaction اسرید.
- منابع در جدول `web_sources` با citation ID و checksum ذخیره و قابل بازبررسی (re-fetch) می‌شوند.
