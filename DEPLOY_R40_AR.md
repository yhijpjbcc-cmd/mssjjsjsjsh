# نشر صدى العراق 4.0 — R21.71

## ما تغير
- Firebase App/Database/Auth لم تعد ملفات `defer` خارجية ثابتة؛ يتم تحميلها بالتسلسل بعد حدث `window.load`، مع مهلة 12 ثانية كي لا يعلّق CDN الخارجي إقلاع الواجهة أو انتظار Firebase بلا نهاية.
- Firebase Messaging تُحمّل عند ضغط المستخدم على تفعيل إشعارات الهاتف فقط.
- طلب `/api/config` له مهلة 5 ثوانٍ ويرجع التطبيق إلى مسارات Railway إذا تعذر تحميل إعدادات Firebase.
- استمر إصلاح شاشة البداية R21.69: الموقع العام لا يُخفى خلف splash، وشاشة البداية تنتهي تلقائياً عبر CSS بعد 5 ثوانٍ.

## بنية ملف ZIP والصور
الأرشيف لا يحتوي مجلداً رئيسياً يلف المشروع. عند فك الضغط تظهر ملفات المشروع مباشرة، والصور الأساسية الثلاث بجانب `index.html` و`server.js`:
- `sadairaq-logo.jpg`
- `sadairaq-app-logo.webp`
- `mastercard-logo.png`

## إعداد Railway
- Builder: `RAILPACK`
- Build command: `npm run build`
- Start command: `npm start`
- Healthcheck path: `/healthz`
- Node.js: `>=22.23.0 <23`
- اربط Railway Volume الحالي بمسار التخزين المطلوب، ولا تحذف الـVolume.

## قبل النشر
1. خذ نسخة احتياطية من الإصدار الحالي ومن Volume.
2. فك ZIP مباشرة داخل جذر المشروع؛ لا تنشئ مجلداً إضافياً حول الملفات.
3. ارفع الملفات إلى خدمة Railway الحالية، وليس كمشروع جديد.
4. احتفظ بكل متغيرات البيئة الحالية، خصوصاً Firebase وSESSION_SECRET وSADA_ENCRYPTION_KEY وإعدادات المزوّدين.
5. تأكد من إصدار Node.js 22.23.0 أو أحدث ضمن سلسلة 22 وأقل من 23.

## بعد النشر
1. انتظر حالة Healthy في Railway.
2. افتح `/healthz` وتأكد من `ok: true` وظهور Build ID الذي يحتوي `R21.71-POST-LOAD-FIREBASE-SDK-AR-20261203`.
3. افتح `/api/release` وتأكد من `deploymentConsistent: true`.
4. اختبر تحديث الصفحة عدة مرات من الهاتف، ثم جرّب تسجيل الدخول والخدمات والتصنيفات.
5. راجع Runtime Logs بحثاً عن `[SADA_R2171_FIREBASE_CORE]` أو `Config fetch failed` إذا تعذر الاتصال.

## حدود الاختبار
الاختبارات المحلية لا تنشر إلى Railway ولا تتحقق تلقائياً من Firebase أو مزودي SMM الحقيقيين. يلزم فحص `/healthz` و`/api/release` وسجلات Railway بعد النشر. لم يتم تنفيذ تسجيل دخول أو طلب أو دفع حقيقي ضمن الاختبارات.
