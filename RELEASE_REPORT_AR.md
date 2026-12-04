# تقرير فحص صدى العراق 4.0 — R21.85

## النطاق

تم فحص ملفات النسخة الحالية وتشغيل مجموعة اختبارات المشروع محلياً على Node.js 22.16 مع تجاوز محلي لشرط الإصدار فقط. الحد الأدنى لإنتاج Railway ما زال Node.js 22.23.0، ولم يتم تجاوز هذا الشرط داخل إعداد الإنتاج.

## نتائج الاختبارات

- البناء وملفات الإنتاج والبيانات الوصفية وإعداد Railway: ناجح مع تجاوز Node المحلي.
- صياغة JavaScript للخادم ووحدات قاعدة البيانات والنسخ الاحتياطي والمزودين: ناجحة.
- SQLite local RTDB: ناجح.
- إنشاء وفك أرشيف ZIP مشفّر واستعادة SQLite: ناجح.
- CAPTCHA والتسجيل وتسجيل الدخول والجلسة دون Firebase وعلى قاعدة فارغة: ناجح.
- منع تحميل إعدادات Telegram من Firebase في وضع local-primary: ناجح.
- لوحة إدارة قاعدة البيانات وحفظ توكن البوت المشفر وإقران /start واستعادة ZIP: ناجح.
- ظهور بطاقة قاعدة البيانات وربطها بالواجهة: ناجح.
- HTTP محلي: الإقلاع دون Firebase، الكتالوج، الإحصائيات، المحافظ، المزودون، وفحص الصحة: ناجح.
- ترحيل الكتالوج إلى SQLite كمصدر واحد وحذف مرايا JSON القديمة بعد التحقق: ناجح.
- اختبارات الواجهة والمنصات والخدمات والطلبات والتمرير: ناجحة.
- اختبار الحمل المحلي: ناجح حسب اختبار المشروع.

## حدود التحقق

- بيئة الاختبار المحلية تستخدم Node.js 22.16، بينما Railway يتطلب `>=22.23.0 <23`؛ لذلك يلزم تأكيد البناء النهائي على Railway بإصدار Node المطلوب.
- لم يتم الاتصال بحساب Railway أو Firebase أو مزودي الخدمة أو بوت تيليجرام الخاص بالمستخدم؛ لم تُختبر أسرار المستخدم الحقيقية أو حدود API الخاصة بالمزودين.
- اختبارات HTTP والمتصفح محلية بمحاكاة الخدمات الخارجية، ولا تعادل اختباراً إنتاجياً على نطاق Railway.
- يجب استيراد/استعادة قاعدة المستخدم الفعلية ومطابقة الأرصدة والطلبات قبل تفعيل `local-primary` أو حذف Firebase.

Build ID:

`SADA-4.0-R21.48-PUBLIC-CAPTCHA-SESSION-RESTORE-FIX-AR-20261129-R21.75-ANDROID-BOOT-LOOP-FIX-20261203-R21.76-MOBILE-TOUCH-SCROLL-FIX-20261203-R21.77-FAST-CATALOG-DATABASE-20261203-R21.78-SQLITE-LOCAL-DATABASE-TELEGRAM-BACKUP-20261203-R21.79-ADMIN-DATABASE-PANEL-ZIP-RESTORE-20261203-R21.80-ROOT-RESTORE-SCRIPT-RAILWAY-BUILD-FIX-20261204-R21.81-STABLE-RAILWAY-START-AND-SAFE-PREFLIGHT-20261204-R21.82-VISIBLE-ADMIN-DATABASE-QUICK-ACTION-20261204-R21.83-SQLITE-CATALOG-SINGLE-SOURCE-20261204-R21.85-LOCAL-PRIMARY-NO-FIREBASE-TELEGRAM-HYDRATION-20261204`

## اختبار تشغيل HTTP مباشر

- شُغّل `node server.js` محلياً على المنفذ 3207 مع `SADA_DATABASE_MODE=local-primary` ومجلد بيانات مؤقت، ومن دون إعداد Firebase.
- `GET /healthz` أعاد HTTP 200، وذكر `databaseMode=local-primary` وSQLite `ready=true`.
- طلب الصفحة الرئيسية `/` أعاد HTTP 200 بحجم 3,377,931 بايت.
- سجل الخادم `SQLITE_CATALOG_READY` و`SQLITE_ADMIN_FREE_SERVICES_READY` دون Firebase.
- هذا اختبار خادم محلي فقط، وليس نشر Railway أو اختبار حسابات المستخدم/المزود/البوت الحقيقي.
