# تقرير الإصدار R21.81 — تثبيت تشغيل Railway

## سبب المشكلة بعد المقارنة

تمت مقارنة R21.77 وR21.78 وR21.79 وR21.80. إعدادات Railway وأوامر بدء الخادم متطابقة في الإصدارات الأربعة:

- Builder: `RAILPACK`
- Build command: `npm run build`
- Start command: `npm start`
- package.json `start`: `node server.js`
- Health check: `/healthz`

لذلك لم يكن سبب الخطأ تغيير طريقة تشغيل الخادم. التغيير الذي أدخلته إصدارات قاعدة البيانات هو إضافة وحدة استعادة؛ كانت في `scripts/restore-database-backup.js` في R21.78 وR21.79، ثم نُقلت إلى `restore-database-backup.js` في الجذر في R21.80. وكان فحص البناء يشغّل `node --check` على الملف قبل التأكد من وجوده، مما يؤدي إلى رسالة Node داخلية `MODULE_NOT_FOUND` إذا لم يصل الملف إلى GitHub أثناء رفع الهاتف.

## ما تغير في R21.81

1. الإبقاء على طريقة تشغيل Railway المجربة كما هي: Railpack + `npm run build` + `npm start` + `node server.js` + `/healthz`.
2. الإبقاء على كل وظائف R21.80، ومنها قاعدة SQLite، لوحة قاعدة البيانات، حفظ توكن Telegram، رفع واستعادة النسخ المشفرة، النسخ الاحتياطي، والمزايا السابقة.
3. نقل التحقق من وجود ملفات الإصدار إلى بداية `preflight` قبل أوامر `node --check`؛ سيظهر اسم الملف الناقص بوضوح.
4. إضافة `Procfile` احتياطي: `web: npm start`.
5. الإبقاء على ملف الاستعادة في جذر المشروع وعدم استخدام مجلد scripts في مسار الإنتاج.
6. تحديث معرّف الإصدار إلى R21.81 دون تغيير رقم التطبيق 4.0.

## حدود التحقق

تم التأكد من محتويات ZIP، واتساق build ID، وتطابق أوامر Railway مع package.json. يجب تشغيل `npm run build` و`npm test` على بيئة Node.js 22.23 أو أحدث ضمن الإصدار 22، ثم تأكيد نشر Railway الفعلي بعد رفع جميع ملفات الجذر إلى GitHub. لا يمكن إثبات اكتمال رفع GitHub أو نجاح Railway الإنتاجي من بيئة الاختبار المحلية وحدها.


## نتائج التحقق في هذه الجولة

- `SADA_ALLOW_OLDER_NODE_FOR_TESTS=1 npm run build`: نجح. استخدم الاختبار المحلي Node.js 22.16؛ شرط الإنتاج لم يتغير ويتطلب Node.js 22.23.0 أو أحدث ضمن الإصدار 22.
- `SADA_ALLOW_OLDER_NODE_FOR_TESTS=1 npm test`: نجحت مجموعة الاختبارات كاملة، بما فيها SQLite والاستعادة المشفرة والتحقق المستقل عن Firebase ولوحة الإدارة والخدمات والتمرير والأداء والحمل المحلي.
- اختبار سلبي متعمد: حُذف `restore-database-backup.js` في نسخة اختبار فقط؛ أوقف فحص البناء التنفيذ برسالة `Missing production file(s): restore-database-backup.js` بدلاً من خطأ `MODULE_NOT_FOUND` المبهم.
- اختبار بدء: شُغّل `npm start` في وضع `local-primary` مع مجلد بيانات محلي؛ أعاد `/healthz` استجابة `200` وحالة `ready` مع `databaseMode=local-primary`.
- لم يتم النشر على حساب Railway الحقيقي، لذلك لا يمكن تأكيد نجاح البناء السحابي قبل رفع جميع الملفات إلى GitHub وتشغيل Deploy.
