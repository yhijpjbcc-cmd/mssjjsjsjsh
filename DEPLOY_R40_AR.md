# صدى العراق 4.0 — R21.85

## ملخص الإصدار

- يحافظ على واجهة إدارة قاعدة البيانات واستعادة ZIP المشفّر.
- في وضع `SADA_DATABASE_MODE=local-primary` تُستخدم SQLite كمصدر البيانات المحلي، مع حواجز تمنع تحميل إعدادات تيليجرام من Firebase.
- إحصائيات لوحة الإدارة وقراءات المستخدمين والمحافظ والمدفوعات والطلبات ومخازن المزودين تقرأ من SQLite عبر المسارات المحلية المختبرة.
- مزامنة الكتالوج المحلية مجدولة كل دقيقة، والنسخ الاحتياطي المشفّر إلى بوت تيليجرام مستقل كل 10 دقائق.
- ملفات JSON القديمة للكتالوج تُرحّل مرة واحدة بعد التحقق، ثم تزال ولا يعاد إنشاؤها في وضع `local-primary`.

## إعداد Railway

- Node.js: `>=22.23.0 <23`.
- Builder: Railpack.
- Build command: `npm run build`.
- Start command: `npm start` (يشغّل `node server.js`).
- Health check: `/healthz`.
- Railway Volume mounted at `/data`.
- `SADA_DATA_DIR=/data`.
- `SADA_DATABASE_MODE=local-primary` فقط بعد استيراد/استعادة قاعدة البيانات والتحقق من المستخدمين والأرصدة والطلبات والمزودين.
- SQLite primary يتطلب Replica واحدة.

## تشغيل الاختبارات

شغّل `npm test` في بيئة Node.js 22.23 أو أحدث ضمن الإصدار 22. في بيئة اختبار أقدم يمكن استخدام `SADA_ALLOW_OLDER_NODE_FOR_TESTS=1` للاختبارات المحلية فقط؛ لا تستخدم هذا التجاوز في Railway.

## حماية البيانات

1. أنشئ نسخة ZIP مشفّرة قبل التحديث.
2. احتفظ بمفاتيح تشفير النسخ الاحتياطية القديمة.
3. لا تحذف Firebase القديمة حتى تتم مراجعة تقرير الترحيل والتأكد من الأرصدة.
4. لا ترفع ملفات قواعد بيانات فعلية أو مفاتيح API أو توكن البوت إلى GitHub.
5. لا تشارك رابط Railway أو توكن البوت علناً.

Build ID:

`SADA-4.0-R21.48-PUBLIC-CAPTCHA-SESSION-RESTORE-FIX-AR-20261129-R21.75-ANDROID-BOOT-LOOP-FIX-20261203-R21.76-MOBILE-TOUCH-SCROLL-FIX-20261203-R21.77-FAST-CATALOG-DATABASE-20261203-R21.78-SQLITE-LOCAL-DATABASE-TELEGRAM-BACKUP-20261203-R21.79-ADMIN-DATABASE-PANEL-ZIP-RESTORE-20261203-R21.80-ROOT-RESTORE-SCRIPT-RAILWAY-BUILD-FIX-20261204-R21.81-STABLE-RAILWAY-START-AND-SAFE-PREFLIGHT-20261204-R21.82-VISIBLE-ADMIN-DATABASE-QUICK-ACTION-20261204-R21.83-SQLITE-CATALOG-SINGLE-SOURCE-20261204-R21.85-LOCAL-PRIMARY-NO-FIREBASE-TELEGRAM-HYDRATION-20261204`
