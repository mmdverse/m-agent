# فونت Spuntino + سطرهای چسبیده — گزارش سوم

تاریخ: ۲۰۲۶-۱۲-۲۹

---

## ۱. فونت

فونت `Spuntino` (طراحی Almairatype Studio — یک display کندنس‌شدهٔ رترو، ALL-CAPS) نصب و به کره وصل شد:

- فایل: `frontend/public/fonts/Spuntino.ttf`
- تعریف: `@font-face` در `src/styles/index.css` با `font-family: 'Spuntino'`
- استفاده: پراپ `fontFamily="Spuntino" font-weight={600}` روی هر سه گوی (هیرو، زیر کارت زنده، زیر پاسخ تمام‌شده). بقیهٔ رابط دست نخورده.
- **مشکل رایج webfont:** اسپرایت‌های گلیف با فونتِ در دسترس در فریم اول پخته می‌شوند و بعد از لود فونت عوض نمی‌شدند.
  حالا `MOrbitalCore` منتظر `document.fonts.load(...)` می‌ماند و `engine.refreshFonts()` کش اسپرایت را دور می‌ریزد.

نتیجه: `MAMAD , JUST.A.DEV` با حروف چاق و باریک Spuntino.

---

## ۲. فاصلهٔ سطرها: چسبیده، مثل مرجع

| | قبل | الان |
| --- | --- | --- |
| گوی خانه | ۱۴ سطر، `lineHeight 1` | **۱۷ سطر**، `glyphScale 0.82`، `lineHeight 0.86`، `spacing 0.92` |
| گوی چت | ۱۴ سطر، `lineHeight 1.3` | **۱۶ سطر**، `glyphScale 0.66`، `lineHeight 0.9` |

`lineHeight` در این موتور نسبتِ فاصله به ارتفاع حرف است؛ کمتر = حرفِ بزرگ‌تر روی همان گامِ سطر ⇒
سطرها به هم می‌چسبند و بافتِ متراکم مرجع ساخته می‌شود. عنوان‌های چت هم به ۱۸ کاراکتر کوتاه شدند
تا روی حلقه‌های کوچک نشکنند.

---

## ۳. ⚠️ مجوز فونت — مهم

`Read-Me!.txt` داخل زیپ می‌گوید:

> «This font is for personal use only… Using this font for any commercial purpose without a
> proper license is a VIOLATION… fined $1999.»

مخزن `mmdverse/m-agent` **عمومی** است، و پوش کردن فونت داخل آن = توزیع عمومی فونت. بنابراین:

- `frontend/public/fonts/Spuntino.ttf` و کپیِ داخل `dist/fonts/` در `.gitignore` قرار گرفتند؛
  فونت فقط در چک‌اوت محلی شما زندگی می‌کند و منتشر نمی‌شود.
- `frontend/public/fonts/README-spuntino.txt` (توضیح مجوز) کامیت شد تا بعداً یادتان نرود.
- اگر روزی خواستید اپ را منتشر/تجاری کنید: یا از
  [payhip.com/Almairatype](https://payhip.com/Almairatype) لایسنس بخرید، یا فقط پراپ
  `fontFamily` را بردارید تا فونت پیش‌فرض سیستم برگردد.

اگر ترجیح می‌دهید فونت در مخزن باشد، بگویید تا اضافه‌اش کنم — ولی ریسکش با شماست.

---

## ۴. آزمون‌ها

| آزمون | نتیجه |
| --- | --- |
| `npx tsc -b` | پاک |
| `npx vitest run` | ۶۹ تست / ۶ فایل — پاس |
| `npm run build` | موفق |
| `scripts/orb-agent-e2e.py` | `ok: true` — `orb_text_follows_the_task`, `orb_text_updates_live`, `no_console_errors` |

تصاویر تازه: `orb-shots/41-home-hero.png` · `42-home-mobile.png` · `43-home-light.png` ·
`22-run-live-orb.png` · `22-app-final.png` · `23-app-mobile.png`.
