صدى العراق 4.0 — R21.71

إصلاحات الإقلاع والتحميل:
- إزالة ملفات Firebase الخارجية من قائمة defer الثابتة التي كانت قد تؤخر DOMContentLoaded عند بطء نطاق gstatic.
- تحميل Firebase App / Database / Auth بالتسلسل بعد تحليل الصفحة، مع مهلة لكل ملف.
- تحميل Firebase Messaging فقط عند طلب تفعيل إشعارات الهاتف.
- تحديد مهلة 5 ثوانٍ لطلب /api/config حتى لا يبقى مسار تهيئة Firebase معلّقاً بلا نهاية.
- الإبقاء على إصلاح R21.69 الذي لا يخفي الموقع خلف شاشة البداية ويحررها تلقائياً بعد 5 ثوانٍ.

الصور الأساسية موجودة في جذر المشروع بجانب index.html وserver.js:
- sadairaq-logo.jpg
- sadairaq-app-logo.webp
- mastercard-logo.png
كما أن أيقونات المنصات المحلية مضمنة في bundled-assets.json ويخدمها الخادم بمساراتها.

التشغيل: npm run build ثم npm start
Railway: RAILPACK / npm run build / npm start / healthcheck /healthz
Node.js: >=22.23.0 <23

اقرأ DEPLOY_R40_AR.md وRELEASE_REPORT_AR.md قبل النشر. احتفظ بمتغيرات البيئة وRailway Volume الحاليين.
