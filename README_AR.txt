صدى العراق 4.0 — R21.65

إصلاح بدء التشغيل: يمنع بقاء صفحة الدخول والتطبيق مخفيين معاً عند حدوث خطأ في تهيئة الواجهة، ويعيد صفحة الدخول إذا لم توجد جلسة نشطة.

التشغيل:
  npm run build
  npm start

Railway:
  Builder: RAILPACK
  Build: npm run build
  Start: npm start
  Health: /healthz
  Node: >=22.23.0 <23

راجع DEPLOY_R40_AR.md لإرشادات النشر، وRELEASE_REPORT_AR.md لتفاصيل سبب الإصلاح وحدود الاختبار.
