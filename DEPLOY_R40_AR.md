# صدى العراق 4.0 — R21.86 SQLite Only

## قاعدة البيانات في هذا الإصدار

- SQLite هي قاعدة البيانات الوحيدة المستخدمة أثناء التشغيل، ولا تحتاج إلى تفعيل وضع خاص.
- أي قيمة قديمة للمتغير `SADA_DATABASE_MODE` يتم تجاهلها؛ لا تضبطه في Railway.
- مسار القاعدة: `${SADA_DATA_DIR}/database/sadairaq.sqlite`.
- عند استخدام Railway اضبط `SADA_DATA_DIR=/data` واربط Volume دائمًا على `/data`.
- احتفظ بنسخة واحدة فقط من الخدمة (Replica واحدة) عند استخدام SQLite على Volume محلي.
- ملفات Firebase التاريخية محفوظة في `database/backup/legacy-firebase/` للرجوع اليدوي فقط؛ لا تُحمّل ولا تتصل بها الخدمة.
- لا تضف مفاتيح Firebase أو Service Account إلى Railway. لا يوجد Firebase SDK أو Firebase Admin أو FCM في مسار التشغيل.

## ما الذي يُحفظ محلياً؟

يشمل التخزين المحلي المستخدمين والجلسات والأرصدة وسجلها، الطلبات والاستردادات، الخدمات والأقسام والكتالوج، تحديثات الأسعار، المزودين وإعداداتهم وأسرارهم، طرق الدفع وطلبات الشحن، الإشعارات، إعدادات بوت تيليجرام وحالاته، مفاتيح API، ومؤشرات المنصات مثل Instagram وTikTok وYouTube وغيرها.

تُنظّم هذه السجلات ضمن مسارات منطقية داخل قاعدة SQLite، مع فهارس مستقلة للمنصات. ليست هناك قاعدة Firebase منفصلة لكل قسم.

## إعداد Railway

- Node.js: `>=22.23.0 <23`.
- Builder: Railpack.
- Build command: `npm run build`.
- Start command: `npm start`.
- Health check: `/healthz`.
- Railway Volume mounted at `/data`.
- Environment variable: `SADA_DATA_DIR=/data`.
- SQLite تتطلب Replica واحدة عند استخدام Volume محلي.

## خطوات النشر واستعادة بيانات الإنتاج

1. أنشئ نسخة احتياطية مشفّرة من قاعدة الإنتاج القديمة قبل تغيير الاستضافة أو الكود.
2. انشر الإصدار على بيئة اختبار أولاً مع Volume دائم على `/data`.
3. من لوحة إدارة قاعدة البيانات، استعد ملف ZIP المشفّر الذي يحتوي قاعدة البيانات الفعلية، ثم تحقق من أعداد المستخدمين والطلبات والأرصدة والخدمات والمزودين.
4. لا تسمح للمستخدمين باستخدام النسخة الجديدة قبل اكتمال الاستعادة والتحقق. ملف المشروع المصدري لا يحتوي قاعدة بيانات المستخدمين الحقيقية؛ التشغيل دون استعادة يبدأ بقاعدة SQLite جديدة وفارغة.
5. أنشئ نسخة احتياطية جديدة بعد نجاح الاستعادة، ثم اختبر النسخ والاسترجاع مرة أخرى.

## ما الذي يبقى خارج قاعدة البيانات؟

- إرسال رسائل البوت والنسخ الاحتياطية يتم عبر Telegram Bot API؛ بيانات البوت وإعداداته تُحفظ محلياً في SQLite.
- تكاملات مزودي الخدمات الخارجية تبقى عبر واجهات API الخاصة بالمزودين لتنفيذ الطلبات ومزامنة الخدمات؛ بيانات المزودين وإعداداتهم المحلية محفوظة في SQLite.
- تسجيل الدخول عبر Google، عند استخدامه، يعتمد مكتبة Google Auth وليس Firebase.

## الاختبارات

شغّل `npm test` على Node.js `22.23.0` أو أحدث ضمن الإصدار 22. يمكن للاختبار المحلي على بيئة أقدم استخدام `SADA_ALLOW_OLDER_NODE_FOR_TESTS=1` فقط؛ هذا التجاوز للاختبار المحلي ولا يصلح للنشر على Railway.

## حماية البيانات

- لا ترفع ملفات SQLite الفعلية أو ملفات النسخ الاحتياطية أو `.env` أو مفاتيح API أو توكن البوت إلى مستودع عام.
- احتفظ بمفاتيح فك تشفير النسخ الاحتياطية القديمة.
- لا تشارك رابط Railway أو توكن البوت علناً.
- مجلد `database/backup/legacy-firebase/` أرشيف مرجعي غير تشغيلي، وقد يحتوي شيفرة إعدادات قديمة؛ لا تنشر محتوياته.

Build ID:

`SADA-4.0-R21.48-PUBLIC-CAPTCHA-SESSION-RESTORE-FIX-AR-20261129-R21.75-ANDROID-BOOT-LOOP-FIX-20261203-R21.76-MOBILE-TOUCH-SCROLL-FIX-20261203-R21.77-FAST-CATALOG-DATABASE-20261203-R21.78-SQLITE-LOCAL-DATABASE-TELEGRAM-BACKUP-20261203-R21.79-ADMIN-DATABASE-PANEL-ZIP-RESTORE-20261203-R21.80-ROOT-RESTORE-SCRIPT-RAILWAY-BUILD-FIX-20261204-R21.81-STABLE-RAILWAY-START-AND-SAFE-PREFLIGHT-20261204-R21.82-VISIBLE-ADMIN-DATABASE-QUICK-ACTION-20261204-R21.83-SQLITE-CATALOG-SINGLE-SOURCE-20261204-R21.85-LOCAL-PRIMARY-NO-FIREBASE-TELEGRAM-HYDRATION-20261204-R21.86-SQLITE-ONLY-DATABASE-FOLDER-20261204`
