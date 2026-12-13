# مُنجِز — الخادم (backend)

هذا الملف يشرح الخادم الذي يشغّل مولّد مشروعات البكالوريا. الواجهة تبقى كما هي على GitHub Pages؛ الخادم يخزن المشروعات ويستدعي نماذج الذكاء الاصطناعي بدل المتصفح.

## الملفات

| ملف | وظيفته |
| --- | --- |
| `app.py` | خادم HTTP (مكتبة بايثون القياسية) وكل المسارات تحت `/api/` و`/admin` |
| `config.py` | قراءة متغيرات البيئة، وقوائم الموديلات لكل مزوّد |
| `db.py` | طبقة قاعدة البيانات: Postgres لو `DATABASE_URL` موجود، وإلا SQLite محلي. ينشئ الجداول تلقائياً |
| `schema.sql` | الجداول: students, sessions, projects, project_assets, project_events, exports, usage, key_state |
| `auth.py` | تسجيل ودخول بكلمة مرور مُهشّرة (scrypt) وجلسات بتوكن |
| `projects.py` | حفظ وقراءة المشروعات مع رقم إصدار (version) لمنع الكتابة فوق نسخة أحدث |
| `pool.py` | بركة المفاتيح: تدوير المفاتيح، تتبّع الحصة، تعليق المفتاح عند 429 |
| `providers.py` | المزوّدون: groq, gemini, openrouter, cohere, cloudflare |
| `genqueue.py` | طابور التوليد و6 عمال، حتى لا يوقف طالبٌ طالباً آخر. (اسمه ليس `queue.py` عن قصد: هذا الاسم يحجب وحدة بايثون القياسية) |
| `admin.py` / `admin.html` | لوحة المالك على `/admin` بنفس إيميل المالك وكلمة مروره |
| `test/backend_test.py` | اختبار شامل عبر HTTP |
| `test/pool_test.py` | اختبار بركة المفاتيح |

## متغيرات البيئة

الأسماء فقط؛ القيم موجودة في إعدادات المشروع على MARFA ولا تُكتب هنا.

- `OWNER_EMAIL` — إيميل المالك، ويُنشأ حسابه تلقائياً عند الإقلاع لو لم يكن موجوداً.
- `BOOTSTRAP_OWNER_PASSWORD` — كلمة مرور المالك الأولية (تُستخدم مرة واحدة عند إنشاء الحساب).
- `SESSION_PEPPER` — سرّ لتوقيع الجلسات. تغييره يخرج كل المستخدمين.
- `DATABASE_URL` — رابط Postgres (Neon). بدونه يعمل الخادم على SQLite، وهذا غير صالح للنشر لأن قرص الخادم يُمحى مع كل نشر.
- `ALLOWED_ORIGINS` — المواقع المسموح لها بالاتصال (GitHub Pages ولوكال).
- `DAILY_CALLS_PER_STUDENT` — سقف استدعاءات الطالب في اليوم (افتراضي 200).
- `GENERATE_WORKERS` — عدد عمال التوليد (افتراضي 6).
- مفاتيح المزوّدين: `GROQ_API_KEY_1`, `GEMINI_API_KEY_1`, `OPENROUTER_API_KEY_1`, `COHERE_API_KEY_1`, `CLOUDFLARE_API_KEY_1` مع `CLOUDFLARE_ACCOUNT_ID`. أضف `_2`, `_3` لأي مزوّد لتوسيع البركة.
- `<PROVIDER>_MODEL` — قائمة موديلات مرتّبة بفاصلة (الأولوية للأول)، مثل `GROQ_MODEL` أو `GEMINI_MODEL`، لتغيير الموديلات دون تعديل الكود.
- بديل لـ `DATABASE_URL`: `DATABASE_HOST` + `DATABASE_USER` + `DATABASE_PASSWORD` + `DATABASE_NAME` (و`DATABASE_PORT`) — مفيدة لو أردت إدخال كلمة المرور كحقل سرّي وحده.

## التشغيل محلياً

```bash
PORT=8123 SESSION_PEPPER=dev-pepper python3 app.py
curl -s http://127.0.0.1:8123/api/health
```

محلياً يستخدم SQLite في مجلد `data/` (خارج git). لا تعتمد عليه في الإنتاج.

## الاختبارات

```bash
python3 test/backend_test.py http://127.0.0.1:8123            # 16 فحصاً
python3 test/backend_test.py http://127.0.0.1:8123 --generate  # + استدعاء نموذج حقيقي
python3 test/pool_test.py
```

الاختبار ينشئ حسابات طلاب مؤقتة، ولذلك يرفض أي عنوان غير محلي إلا لو مرّرت `--allow-prod` صراحةً. لا تشغّله على خادم الإنتاج: ستظهر حسابات تجريبية في لوحة المالك.

## المسارات

- `GET /api/health` — حالة الخادم والقاعدة والمفاتيح.
- `POST /api/signup`, `POST /api/login`, `POST /api/logout`, `GET /api/me`.
- `GET /api/projects`, `POST /api/projects`, `GET|PUT|DELETE /api/projects/<id>`.
- `POST /api/generate` — استدعاء نموذج عبر البركة (يرجّع `code: "busy"` عند الامتلاء، و`code: "daily_cap"` عند بلوغ السقف).
- `GET /admin` — لوحة المالك: الطلاب، مشاريعهم، أقسامهم، كلماتهم، استدعاءاتهم اليومية.

## النشر

1. ادفع إلى `github.com/Mohamed-Elbana456/bac-research` (الفرع `main`).
2. من شاشة النشر على MARFA اضغط "انشر تاني" على صف المشروع `bac-research`.
3. النشر يمحو مجلد البناء والقرص، ويقرأ متغيرات البيئة من جديد. البيانات تبقى في Postgres فقط.

## ملاحظات وقعنا فيها فعلاً

- بركة المفاتيح: المفتاح يُعلَّق عند 429 أو فشل كل موديلاته، ثم يعود بعد فترة الهدنة.
- مهلة المزوّد 45 ثانية؛ بدونها كان مزوّد صامت يوقف الطابور 90 ثانية.
- بعض مزوّدي الخدمة يرفضون User-Agent الافتراضي لبايثون (403)؛ لذلك يُرسَل User-Agent حقيقي.
- موديلات Groq القديمة (llama-3.3-70b-versatile) لم تعد تُخدم على هذا المفتاح؛ القوائم الحالية في `config.py`.
- Neon المجاني يوقف الحساب عند الخمول؛ أول استعلام بعد الإيقاظ يستغرق نحو ثانية، و`db.retry` يعيد المحاولة بدل إرجاع خطأ.
