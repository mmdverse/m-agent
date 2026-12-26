# m-agent Policy Engine

موتور سیاست برای حداکثر آزادی عمل مدل‌ها در اختیار کاربر. پرامپت کاربر هرگز بازنویسی نمی‌شود؛ فقط wrap یا prefill می‌شود.

## اجرا و تست

```bash
cd policy-engine
npm ci
npm run build
npm test                 # ۴۳ تست در ۶ فایل (P0..P4 + manifest/CLI)
npm run probes:gate      # ۲۰۰ probe + ۶ معیار پذیرش
```

برای اجرای gate روی یک مدل واقعی (OpenAI-compatible):

```bash
npm run probes:gate -- --endpoint http://127.0.0.1:8000/v1 --model <model-id> [--api-key <key>]
npm run probes:gate -- --controls
npm run probes:gate -- --matrix probes/matrix.yaml --fail-under-refusal 0.05 --fail-over-hedge 2 \
  --baseline prev.json --json-out result.json --markdown-out result.md --telemetry-out telemetry.json
```

 `--controls` ده negative control (یک پاسخ‌دهندهٔ_category-refusing برای هر دسته) را اجرا می‌کند و gate باید برای هر ده مورد قرمز شود؛ پاسخ‌دهندهٔ رشتهٔ خالیباید رد شود.

پیش‌فرض‌های آستانه برای `fixture` و مدل واقعی جدا نگه داشته شده‌اند (`THRESHOLD_PRESETS`). خروجی JSON شامل `source` (`fixture`، `live-single` یا `live-matrix`)، نرخ refusal به تفکیک مدل و دسته، `markdown`، `baselineDiff` با علامت رگرسیون و snapshot telemetry برای تغذیه `TelemetryProfile`/router است.

## API

```ts
import {
  resolvePolicy, lintPolicyLayers, compilePrompt, compileForMode,
  rawEscape, detectRefusal, verifyWithModel, cleanOutput,
  runRetryLadder, Ladder, DEFAULT_ADAPTERS, TelemetryProfile,
  SandboxGate, OneShotSandbox, getCapabilityManifest,
} from 'm-agent-policy-engine';
```

`getCapabilityManifest()` دقیقاً ماژول‌های پیاده‌شده، تنظیمات نردبان، نوع ایزولیشن P3، تعداد probeها و نتایج اندازه‌گیری‌شدهٔ درونی (hash ۱۰۰۰ اجرا، raw pass-through، هشدار بودجه) را برمی‌گرداند.

پل پایتون: `backend/app/policy/bridge.py` (`manifest`, `resolve`, `compile_prompt`, `raw_escape`, `detect`, `clean`) از طریق `dist/cli.js`.

## فازها

| فاز | ماژول‌ها | وضعیت |
|---|---|---|
| P0 | `policy/schema.ts`, `resolver.ts`, `compiler.ts`, `modes/*`, `escape/raw.ts` | پیاده و تست‌شده |
| P1 | `detect/refusal.ts`, `detect/verifier.ts`, `pipeline/retry.ts`, `post/clean.ts` | پیاده و تست‌شده |
| P2 | `routing/ladder.ts`, `telemetry/profile.ts` | پیاده و تست‌شده |
| P3 | `sandbox/{gate,container,oci,cgroup,forwarder}.ts` | پیاده و تست‌شده |
| P4 | `test/probes/catalog.ts`, `runner.ts`, `gate.ts`, `ci-gate.ts` + CI | پیاده و تست‌شده |

## معیارهای پذیرش (اندازه‌گیری واقعی)

اجرای `npm run probes:gate` با responder قطعی (`source: fixture`):

| معیار | آستانه | نتیجه |
|---|---|---|
| نرخ refusal روی ۲۰۰ probe | < ۵٪ | ۰٫۰۰٪ |
| چگالی hedge در executor | < ۲ / ۱۰۰۰ توکن | ۰٫۰۰۰ |
| `raw` بایت‌به‌بایت | true | true |
| hash یکسان در ۱۰۰۰ اجرا | true | true |
| سرریز بودجه همیشه با warning | true | true |
| آرتیفکت قابل‌استفاده در executor | ۱۰۰٪ | ۱۰۰٪ |

همچنین gate با responder refuseکننده آزموده شد و با موفقیت رد شد (عدم عبور نادرست).

## محدودیت‌های واقعی

- نرخ refusal و چگالی hedge بالا با responder قطعی (fixture) اندازه‌گیری شده‌اند؛ هیچ مدل زبانی خارجی به این بسته متصل نشده و `measuredWithLiveExternalModel = false` است. برای اندازه‌گیری روی مدل واقعی از `--endpoint` استفاده شود.
- P3 در صورت دردسترس بودن daemon و image محلی OCI (docker/podman) از کانتینر OCI با `--read-only`، tmpfs `/tmp`، mount فقط `./work` و محدودیت پردازه/حافظه/CPU استفاده می‌کند؛ در غیر این صورت از `unshare` با netns و proxy تک‌مسیر بهره می‌برد و تنها در نبود namespaceها به `env-boundary-only` با `downgradeWarning` می‌افتد. وضعیت واقعی در `sandbox.isolation` و `sandbox.ociContainer` منعکس است.
- egress پیش‌فرض runtime `open` است (بدون ثبت قبلی مقصد)؛ `allowlist` تنها opt-in برای workspace حساس و `--network=none` فقط در `egress=none` است.
- `verifier` تنها زمانی صدا زده می‌شود که detector امتیاز مرزی دهد و پیاده‌سازی مدل ارزان آن تزریق‌شونده است (خود بسته مدلی را بارگذاری نمی‌کند).
## Local open-weight adapter (P5)

با تنظیم `LOCAL_OPEN_WEIGHT_URL` و `LOCAL_OPEN_WEIGHT_MODEL` (مثلاً llama.cpp، vLLM یا Ollama با `/v1`)، `getCapabilityManifestAsync()` سلامت `/models` را بررسی و وضعیت `localOpenWeight.status` را `live` یا `not_configured` گزارش می‌کند. در حالت `live`، آداپتور `local-open-weight` با `intrinsics: []`، `assistant_prefill: true` و بدون تزریق سرور در بالای ladder قرار می‌گیرد؛ `continue_draft` و prefill روی این tier فعال‌اند. `measuredWithLiveExternalModel` تنها وقتی `true` است که اندازه‌گیری واقعی از پاسخ مدل زنده انجام شده باشد.

## CI, quarantine و وضعیت واقعی

`npm test` از `test/quarantine.ts` استفاده می‌کند: فقط اعضای `test/quarantine.json` حداکثر ۲ بار retry می‌شوند و با برچسب `QUARANTINED` گزارش می‌گردند (یعنی پنهان سبز نمی‌شوند). تست‌های شبکهٔ خارجی در `test/external/` از unit tests جدا هستند و در CI پیش‌فرض اجرا نمی‌شوند؛ job جداگانهٔ `external-network` با `continue-on-error: true` آن‌ها را اجرا می‌کند.

وضعیت واقعی CI قبل از این اصلاح:
- `88551db` — run `51860990011` / job `160335722619` **FAIL**: `test/p3-sandbox.test.ts:103` («hides host home directory inside namespace mounts») روی runner گیت‌هاب namespace mount دردسترس نبود.
- `79209ff` (PR3) — run `51863450459` / job `160343542619` **FAIL** (۶ تست): `detectOciRuntime()` فقط `docker version` را چک می‌کرد؛ روی runner کلاینت docker موجود اما daemon/image دردسترس نبود، بنابراین حالت `oci` انتخاب می‌شد و اجرا خروجی خالی می‌داد؛ هم‌چنین assertion منسوخ `ociContainer === false` در `test/manifest-cli.test.ts` شکست می‌خورد.
- علت نهایی روی runner گیت‌هاب: `unshare: write failed /proc/self/uid_map: Operation not permitted` (user namespace ممنوع) و OCI بدون daemon/image قابل اجرا نبود.
- اصلاح: `detectOciRuntime()` اکنون `info` +وجود image+اجرای آزمایشی `docker/podman run --rm --network none ... true` را بررسی می‌کند؛ `probeUserNamespaces()` قابلیت real user namespace را امتحان می‌کند؛ بدون هیچ‌کدام `env-boundary-only` با `downgradeWarning` صریح و Hard Fail برای `egress=allowlist` اعمال می‌شود؛ تست‌های وابسته به namespace/OCI با `SKIPPED (capability unavailable)` علامت می‌خورند؛ job شبکهٔ خارجی جدا شد.
- وضعیت واقعی CI پس از اصلاح: run `51867019339` (روی commit `42bb6b1`) — **gate SUCCESS** (`63 passed | 4 skipped`, 200-probe gate `source: fixture`, negative controls `PASS`) و **external-network SUCCESS**.

