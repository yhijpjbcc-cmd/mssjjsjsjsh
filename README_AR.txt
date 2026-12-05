صدى العراق 4.0 — الإصدار R25.14

التشغيل محليًا
- يتطلب Node.js 22.23.0 (الإصدار 22).
- بعد فك الحزمة، افتح الطرفية في مجلد package.json مباشرة.
- نفّذ: npm install ثم npm run build ثم npm start.
- أمر التشغيل الفعلي: node server.js.

النشر على Railway
- ارفع محتويات الحزمة مباشرة إلى جذر مستودع GitHub؛ لا ترفع مجلد project كطبقة إضافية ولا تترك package.json داخل مجلد فرعي.
- Build Command: npm run build.
- Start Command: npm start.
- فحص الصحة: /healthz.
- Railway يستخدم الإعدادات الموجودة في railway.json، ونسخة Node محددة في .node-version و.nvmrc.
- لا تحتاج خدمة ترجمة منفصلة كي يعمل الموقع في R25.14.

التخزين الدائم
- اربط Railway Volume بمسار /data واضبط SADA_DATA_DIR=/data للاحتفاظ بقاعدة SQLite بعد إعادة النشر.
- لا تحذف قاعدة البيانات أو Volume أثناء النشر.

بنية ZIP
- ZIP يبدأ بملفات المشروع مباشرة (package.json وserver.js وrailway.json) مع مجلدات database/ وtests/ وtranslation-engine/ داخل الجذر. لا يوجد مجلد project/ إضافي.
