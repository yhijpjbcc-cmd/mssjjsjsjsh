صدى العراق 4.0 — الإصدار R25.9

المشروع
- تطبيق Node.js مع SQLite محلية كمصدر البيانات الأساسي.
- واجهة عربية/إنجليزية، إدارة مزودين وخدمات وطلبات، ونسخ احتياطية ZIP عادية.
- معرف البناء والإصدار موجودان في BUILD_ID.txt وversion.txt.

التشغيل والنشر
1. استخدم Node.js 22.23.0 أو أحدث ضمن الإصدار 22 وأقل من 23.
2. نفّذ npm install ثم npm run build ثم npm start.
3. على Railway: Railpack، npm run build، npm start، وفحص /healthz.
4. اربط Volume على /data واضبط SADA_DATA_DIR=/data واستخدم Replica واحدة.

الترجمة
- يتم حفظ الاسم والوصف العربي والإنجليزي في حقولهما.
- تشمل ترجمة الكتالوج الأقسام والخدمات والأوصاف.
- MyMemory المجاني له حدود؛ للكتالوجات الكبيرة أضف SADA_GOOGLE_TRANSLATE_API_KEY أو إعداد Azure: SADA_AZURE_TRANSLATOR_KEY وSADA_AZURE_TRANSLATOR_REGION.

النسخ الاحتياطية
- ZIP وSQLite والاعتمادات في النسخ الجديدة غير مشفّرة، ولا يتطلب الاسترداد مفتاح تشفير.
- قد يحتوي الملف على بيانات مستخدمين وطلبات ومفاتيح API وتوكن بوت كنص واضح. احمه ولا تشاركه علناً.
- ZIP.ENC القديم غير مدعوم؛ راجع DEPLOY_R40_AR.md وRELEASE_REPORT_AR.md.

الاختبارات
- شغّل npm test على Node.js المدعوم.
- تجاوز SADA_ALLOW_OLDER_NODE_FOR_TESTS=1 للاختبار المحلي فقط على Node.js أقدم، وليس للنشر.
