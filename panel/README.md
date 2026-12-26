# لوحة المالك على Vercel

اللوحة نفسها (admin.html) بتتخدم من Vercel على **https://munjez-panel.vercel.app**، والـAPI والبيانات زي ما هي على MARFA (`https://marfa.onrender.com/p/bac-research-d8e4/`). مفيش نسخة تانية من البيانات ولا من الحسابات: الصفحة من Vercel، وكل نداء بيروح لنفس الخادم.

## الملفات

| ملف | وظيفته |
| --- | --- |
| `index.html` | نسخة من `admin.html` بعد حقن `<script>window.ADMIN_API_BASE=location.origin;</script>` في `<head>`، عشان الصفحة تعرف إن الـAPI على نفس العنوان |
| `api/[...path].js` | بروكسي: بيحوّل كل `/api/*` على `https://marfa.onrender.com/p/bac-research-d8e4/api/*`، وبيعيد المحاولة مرة لو الخادم المجاني كان بينشّط |
| `vercel.json` | rewrite لكل `/api/*` على الدالة + `maxDuration: 60` |

المشروع اسمه `munjez-panel` على Vercel. حماية Vercel Authentication مقفولة للمشروع ده، لأن اللوحة ليها دخولها الخاص (إيميل المالك وكلمة المرور).

## إعادة النشر بعد أي تغيير في admin.html

```sh
mkdir -p public
sed 's|<head>|<head><script>window.ADMIN_API_BASE=location.origin;</script>|' admin.html > public/index.html
```

بعد كده ارفع `public/index.html` و`api/[...path].js` و`vercel.json` كمشروع جديد بـ Vercel API:

```sh
curl -X POST https://api.vercel.com/v13/deployments \
  -H "Authorization: Bearer $VERCEL_TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"munjez-panel","target":"production","files":[
        {"file":"index.html","data":"<base64>","encoding":"base64"},
        {"file":"api/[...path].js","data":"<base64>","encoding":"base64"},
        {"file":"vercel.json","data":"<base64>","encoding":"base64"}]}'
```

التوكن محفوظ في الـvault باسم «Vercel deploy token (Tarek Academy)».

## ملاحظات

- أي تغيير في `admin.html` لازم يتنشر على MARFA الأول (عشان الطلاب والـAPI)، وبعدين يتنشر هنا عشان صفحة اللوحة تبقى نفس النسخة.
- `api/[...path].js` بيرجّع رسالة عربية لو الخادم مش مستجيب (`backend_unreachable`)، واللوحة نفسها بتعيد المحاولة على قراءات GET.
- حد أقصى لحجم رد الدالة على Hobby هو 4.5MB؛ تصدير البيانات الكامل (2.8MB حالياً) بيمشي، ولو المشاريع كبرت أوي ممكن يتعدى الحد.
