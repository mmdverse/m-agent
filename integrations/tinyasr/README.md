# TinyASR — استریم دیکته فارسی برای m-agent

موتور STT دیکته زنده (دکمه VoicePill در PromptBar). آفلاین، Apache-2.0، پک فارسی ~۳۴MB.
منشأ: [dkaraush/tinyasr](https://github.com/dkaraush/tinyasr) @ `82df8aa` + مدل‌های
[TelegramMessenger/TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) روی HF.

## ساختار

```
integrations/tinyasr/
├── src/transcribe.rs          CLI فایل‌محور (PoC/تستی)
├── src/transcribe-stream.rs   CLI استریم — پروتکل پرامپت‌بار
├── bin/transcribe-stream      باینری ساخته‌شده (gitignored، خروجی setup.sh)
└── setup.sh                   کلون+بیلد+دانلود مدل+smoke test
```

## نصب

```bash
bash integrations/tinyasr/setup.sh
```

نیازمندی: git، curl، python3. بیلد با rustup stable (اگر cargo نبود خودش نصب می‌کند —
system rustc قدیمی برای intrinsicهای avx512 کافی نیست).

خروجی‌ها: `integrations/tinyasr/bin/transcribe-stream` و `data/models/tinyasr/{fa.tzf,silero_vad.onnx}`
(هر دو gitignored).

## پروتکل `transcribe-stream`

args: `transcribe-stream <asr.tzf> <vad.onnx> <lang> [beam=4] [threads=4]`

**stdin** — پیام‌های length-prefixed (little-endian):

```
[u32 n][n bytes i16le PCM @16kHz mono]
n == 0  →  flush (بدون صدای جدید، فقط وضعیت را دوباره emit می‌کند)
EOF     →  پایان صدا؛ session.finish() و خط نهایی
```

**stdout** — بعد از *هر* پیام دقیقاً یک خط JSON (فلاش‌شده):

```json
{"committed":"جمله‌های بسته‌شده.","partial":"جمله باز در حال رشد","final":false}
{"committed":"متن نهایی کامل.","partial":"","final":true,"words":17,"seconds":14.83,"rtf":0.38}
```

- `committed` = جملات بسته‌شده (VAD/EOU بسته) — فقط اضافه می‌شود؛ البته `Replace` (tinypar)
  ممکن است کل committed را جابجا کند.
- `partial` = جمله باز؛ با هر re-decode ممکن است وسط جمله تغییر کند (عین تلگرام).
- خطای مهلک → stderr + exit 1.

## سیم‌کشی m-agent

`backend/app/multimodal/dictate.py` (`/ws/dictate`): هر فریم باینری WS = یک پیام
length-prefixed برای subprocess؛ هر خط stdout = یک WS text. مرورگر PCM 16k mono i16
را از AudioWorklet می‌فرستد؛ VoicePill (hold) کنترل چرخه را دارد.

اندازه‌گیری PoC (fa_test.wav، ۱۴.۸۳s): اولین کلمه ~۰.۴s، تأخیر هر چانک معمولاً ~۱ms و
حداکثر ۲۸۳ms (re-decode دوره‌ای)، decode کل ≈ ۲s.
