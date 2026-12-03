# نشر صدى العراق 4.0 — R21.74 Android Fast Boot Recovery

## إصلاح الإقلاع
- حُوّلت 129 كتلة JavaScript قديمة في جسم الصفحة إلى كتل غير تنفيذية أثناء تحليل HTML.
- بعد اكتمال بناء DOM والسماح بأول رسم، تُنفّذ هذه الكتل كسكربتات كلاسيكية منفصلة وبالترتيب الأصلي.
- تُعاد مستمعات `DOMContentLoaded` و`window.load` القديمة مرة واحدة بعد تجهيز السكربتات، لتقليل خطر تعطّل وظائف الواجهة بسبب تغيير توقيت التحميل.
- بقي سكربت مراقبة شاشة البداية المبكر فعالاً، وأضيف إطلاق احتياطي مستقل عبر CSS.
- أصبح إظهار صفحة الدخول فورياً عند استدعاء `launchApp`، وأزيل مسار إعادة التحميل التلقائي عند استعادة الصفحة من الذاكرة الخلفية.
- يحمّل Firebase SDK بعد حدث تحميل الصفحة وبشكل متسلسل مع مهل زمنية؛ لم يُحوّل المشروع إلى وضع local-only.

## Firebase
- استعادة عنوان Realtime Database الافتراضي السابق: `https://sada-iraq-app-default-rtdb.firebaseio.com`.
- يبقى `FIREBASE_DATABASE_URL` أو عنوان الاتصال المحفوظ في لوحة الإدارة أعلى أولوية.
- لا تحذف أو تغيّر متغيرات `FIREBASE_SERVICE_ACCOUNT_JSON` أو `FIREBASE_SERVICE_ACCOUNT_BASE64` أو `FIREBASE_DATABASE_SECRET` الموجودة في Railway.
- إذا بقي `SADA_STORAGE_MODE=local` من تجربة قديمة، احذفه من متغيرات Railway لتفادي الالتباس؛ الكود الحالي لا يستخدمه لإيقاف Firebase.

## النشر على Railway
1. احتفظ بنسخة احتياطية من الكود والبيانات الحالية.
2. فكّ ZIP وارفع **المحتويات مباشرة إلى جذر المشروع**؛ لا تضع الملفات داخل مجلد فرعي إضافي.
3. لا تستبدل أو تحذف Railway Volume أو بيانات المستخدمين المخزنة على الاستضافة.
4. لا تحذف أسرار Firebase الحالية أو بقية متغيرات البيئة.
5. اضبط Node.js على `>=22.23.0 <23`.
6. إعداد `railway.json` يستخدم `npm run build` للبناء و`npm start` للتشغيل، وفحص الصحة `/healthz`.
7. بعد اكتمال النشر افتح `/api/release`. يجب أن يظهر `deploymentConsistent: true` و`deferredRuntimeScriptCount: 129` و`deferredRuntimeConsistent: true`، وأن يحتوي `buildId` على `R21.74-ANDROID-FAST-BOOT`.
8. افتح `/api/health`. يجب أن يظهر `firebaseUrlConfigured: true`. وعند إعداد بيانات اعتماد Firebase الخادمية يجب أيضاً أن يظهر `firebaseServerAuthConfigured: true`.

## ملفات الصور
الصور `sadairaq-logo.jpg` و`sadairaq-app-logo.webp` و`mastercard-logo.png` موجودة مباشرة في جذر الأرشيف بجانب `index.html` و`server.js`.

## التحقق والحدود
- اختبارات JavaScript والانحدار واختبار محاكاة ترتيب السكربتات واختبار الحمل المحلي اجتازت التشغيل.
- فُحص الخادم محلياً: `/` وإعادة تحميل `/` و`/healthz` و`/api/release` و`/api/config` أعادت HTTP 200، وملفات الصور أعادت HTTP 200.
- بيئة الاختبار لا تحتوي بيانات اعتماد حساب Firebase الخادمي ولا اتصال Railway الإنتاجي؛ لذلك لا تعتبر نتائج الاختبار المحلي إثباتاً لصلاحيات قاعدة Firebase أو نجاح النشر الحقيقي.
