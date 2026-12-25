# انتشار سریع به GitHub

- مخزن: `https://github.com/mmdverse/m-agent` (شاخه `main`)
- کانفیگ بدون راز: `config/github-publish.json` (owner/repo/branch/remote)
- اسکریپت پوش: `scripts/github-push.sh`

## تنظیم توکن (یک‌بار)
توکن **هرگز در مخزن، کانفیگ یا زیپ ذخیره نمی‌شود**. یکی از دو روش:
```bash
# روش ۱: فایل محلی نادیده‌گرفته‌شده توسط git
cp .env.publish.example .env.publish
# سپس GITHUB_TOKEN=... را داخل .env.publish بگذارید (chmod 600)

# روش ۲: متغیر محیطی موقت
export GITHUB_TOKEN=...
```

## پوش سریع تغییرات
```bash
./scripts/github-push.sh "توضیح کوتاه تغییرات"
# یا بدون پیام → پیام زمان‌دار خودکار ساخته می‌شود
./scripts/github-push.sh
```
اسکریپت `git add -A`، commit و push به `main` را انجام می‌دهد و توکن را فقط به‌صورت هدر HTTP در هنگام push ارسال می‌کند (در `.git/config` یا لاگ ذخیره نمی‌شود).

## نکته امنیتی
اگر توکن در پیام/گفتگو یا جای عمومی به اشتراک گذاشته شده، پیشنهاد می‌شود پس از اتمام کار آن را در GitHub rotate کنید یا از Fine-grained PAT با دسترسی محدود به مخزن `m-agent` استفاده کنید.
