صدى العراق 4.0 — R21.72

التشغيل دون Firebase:
- الموقع يعمل بوضع local-only تلقائياً إذا لم يتم ضبط FIREBASE_DATABASE_URL ولم توجد وصلة Firebase محفوظة من لوحة الإدارة.
- لضمان تعطيل Firebase حتى عند بقاء إعداد قديم في Railway Volume أو Environment Variables، اضبط SADA_STORAGE_MODE=local في Railway.
- لا يحتاج فتح الصفحة أو عرض واجهة الدخول إلى Firebase.
- إنشاء الحساب وتسجيل الدخول يعملان محلياً عبر ملفات JSON، وكلمات المرور تُحفظ بصيغة scrypt hash.
- اربط Railway Volume بمجلد البيانات حتى تبقى الحسابات والإعدادات المحلية بعد إعادة النشر. من دون Volume قد تفقد الملفات المحلية عند استبدال نسخة التشغيل.
- ميزات المزامنة المباشرة والإشعارات وبعض عمليات الخدمات والطلبات المرتبطة بقاعدة Firebase لن تتوفر في وضع local-only؛ لكنها لا تمنع فتح الموقع أو تسجيل الدخول.

الصور الأساسية موجودة في جذر المشروع بجانب index.html وserver.js:
- sadairaq-logo.jpg
- sadairaq-app-logo.webp
- mastercard-logo.png
أيقونات المنصات المحلية مضمّنة في bundled-assets.json ويخدمها الخادم بمساراتها.

التشغيل: npm run build ثم npm start
Railway: RAILPACK / npm run build / npm start / healthcheck /healthz
Node.js: >=22.23.0 <23

فك ZIP مباشرة في جذر المشروع؛ لا تنشئ مجلداً إضافياً حول الملفات. احتفظ بمتغيرات البيئة الأخرى وRailway Volume الحاليين. لا تضف إعدادات Firebase لتشغيل الواجهة.
اقرأ DEPLOY_R40_AR.md وRELEASE_REPORT_AR.md قبل النشر.
