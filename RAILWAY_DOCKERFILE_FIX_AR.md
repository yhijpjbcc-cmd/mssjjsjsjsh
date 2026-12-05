# تقرير إصلاح نشر Railway — صدى العراق R25.15

## سبب تغيير طريقة البناء

كانت خدمة الموقع الرئيسية تستخدم Railpack. في سجل Railway ظهر تثبيت `mise elixir@1.20.5-otp-29` رغم أن ملفات مشروع الموقع لا تطلب Elixir، ولا يوجد `mix.exs` في الحزمة المسلّمة. لتفادي اكتشاف اللغات والحزم من مستودع GitHub أو إعدادات Railpack، تم تثبيت باني خدمة الموقع على Dockerfile صريح يستخدم `node:22.23.0-bookworm-slim`.

هذا يعيد خدمة الموقع إلى متطلبها الفعلي كما في الإصدار القديم: Node.js فقط. لم يتم حذف محرك الترجمة Python. بقي `translation-engine/Dockerfile` مخصصاً لخدمة الترجمة المستقلة.

## التغييرات

- إضافة `Dockerfile` في جذر المشروع لخدمة الموقع الرئيسية.
- تثبيت Node.js على `22.23.0` داخل صورة البناء والتشغيل.
- تشغيل `npm ci --omit=dev --no-audit --no-fund` باستخدام `package-lock.json`.
- تشغيل `npm run build` داخل صورة Docker قبل التسليم.
- تغيير `railway.json` إلى `builder: DOCKERFILE` و`dockerfilePath: Dockerfile`.
- تحديث `build-preflight.js` للتحقق من Dockerfile بدلاً من اشتراط Railpack.
- إضافة `.dockerignore` لتجنب إدخال `.git` و`node_modules` والملفات البيئية المحلية إلى صورة الإنتاج.
- الإبقاء على `npm start` وفحص الصحة `/healthz` ونسخة SQLite الاحتياطية قبل النشر.
- الإبقاء على ملفات ومجلد `translation-engine/` وDockerfile الخاص به دون تغيير.
- تحديث رقم البناء إلى R25.15 بشكل متطابق في `package.json` و`config.json` و`BUILD_ID.txt` و`index.html` و`api-addon.js`.

## إعداد خدمة الموقع في Railway

- Source: مستودع المشروع كاملاً.
- Root Directory: `/` (جذر المستودع، حيث يوجد `package.json` و`Dockerfile`).
- Config-as-code file: `/railway.json` إن كان الحقل يتطلب مساراً صريحاً.
- Builder: يجب أن يظهر Dockerfile، وليس Railpack.
- Dockerfile Path: `Dockerfile`.
- Start Command: `npm start`.
- Volume Mount: `/data`.
- Variable: `SADA_DATA_DIR=/data`.

## خدمة محرك الترجمة المستقل

إذا كانت خدمة `SadaTranslator` مستخدمة، تبقى خدمة منفصلة من المستودع نفسه مع Root Directory `/translation-engine` وDockerfile الخاص بها. لا تستخدم Dockerfile الجذر الخاص بالموقع لهذه الخدمة.

## نتائج الفحص المحلي وحدوده

- `npm run build`: PASS باستخدام تجاوز محلي معلن لإصدار Node؛ بيئة هذه الجلسة Node.js 22.16، بينما صورة الإنتاج مثبتة على 22.23.0.
- تشغيل `server.js` محلياً: PASS؛ `/healthz` أعاد `ready`، و`/api/release` أعاد معرّف البناء المطابق لـ`package.json`.
- فحص ملفات الإصدار: PASS؛ 32 ملفاً مطلوباً، وإعداد DOCKERFILE، ومسارات البداية والصحة والنسخ الاحتياطي، وصياغة JavaScript.
- `npm ci` المحلي: لم يكتمل بسبب تعذر تنزيل إحدى حزم npm من الشبكة في بيئة الفحص (`web-streams-polyfill` غير موجود في الكاش المحلي). لذلك لا أزعم نجاح تثبيت الاعتماديات محلياً.
- `npm test`: لم يكتمل؛ توقّف اختبار `local-primary-http-regression` عند طلب `POST /api/admin/services/import` بسبب مهلة HTTP قدرها 5 ثوانٍ. لم أغيّر هذا السلوك لأنه خارج تعديل النشر، ويحتاج فحصاً وظيفياً منفصلاً.
- لا يتوفر Docker Engine في بيئة الفحص، ولم يتم الاتصال بحساب Railway؛ لذلك لم تُبنَ صورة Docker هنا ولم يُنفّذ نشر حي.

نجاح نشر Railway لا يُعد مثبتاً إلا عندما يظهر في سجل البناء `Using Detected Dockerfile!` ثم تنجح مراحل `npm ci` و`npm run build` ويبدأ الخادم وتنجح healthcheck.
