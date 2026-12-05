# تشغيل ونشر صدى العراق R25.14

## طريقة التشغيل محليًا

استخدم Node.js `22.23.0` (الإصدار 22). بعد فك ضغط الحزمة، افتح الطرفية داخل المجلد الذي يظهر فيه `package.json` مباشرة، ثم نفّذ:

```bash
npm ci
npm run build
npm start
```

أمر التشغيل الفعلي هو `node server.js`، ويُتاح كذلك عبر `npm start`. لا تشغّل `npm run build` كأمر تشغيل دائم؛ هو فحص قبل التشغيل.

## طريقة النشر على Railway

ارفع **محتويات الحزمة** إلى جذر مستودع GitHub، بحيث يكون `package.json` و`server.js` و`railway.json` مباشرة في جذر المستودع، وليس داخل مجلد فرعي اسمه `project`. اجعل Root Directory فارغًا أو `/` إذا كان المشروع في جذر المستودع. إعدادات المشروع المحددة هي:

- Node.js: `22.23.0` (تثبته ملفات `.node-version` و`.nvmrc`).
- Build Command: `npm run build`.
- Start Command: `npm start`.
- Health check: `/healthz`.

من Railway أوامر البناء والتشغيل مضبوطة بالفعل في `railway.json`. لا تحتاج إلى إضافة خدمة ترجمة ثانية كي يبدأ الموقع في الإصدار R25.14.

## التخزين الدائم

للمحافظة على SQLite والبيانات بعد إعادة النشر، اربط Railway Volume على `/data` واضبط `SADA_DATA_DIR=/data`. النسخ الاحتياطي قبل النشر مضبوط بأمر `npm run backup:before-deploy` في `railway.json`. لا تحذف الـVolume أو قاعدة البيانات الحالية أثناء إصلاح النشر.

## بنية الحزمة بعد فك الضغط

الحزمة مضغوطة من جذر المشروع مباشرة: تظهر ملفات مثل `package.json` و`server.js` و`railway.json` فور فك الضغط، وتبقى مجلدات المشروع الفرعية مثل `database/` و`tests/` و`translation-engine/` في أماكنها داخل الجذر. لا يوجد مجلد إضافي باسم `project/` يلفّ كل الملفات.


## إعداد نشر R25.15 الحالي
خدمة الموقع الرئيسية تستخدم Dockerfile في جذر المستودع (Node.js 22.23.0)، وليس Railpack. Root Directory هو `/`، وDockerfile Path هو `Dockerfile`، وأمر التشغيل `npm start`. محرك الترجمة Python يظل خدمة مستقلة من `/translation-engine`. راجع `RAILWAY_DOCKERFILE_FIX_AR.md`.
