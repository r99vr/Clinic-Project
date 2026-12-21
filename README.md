# نظام عيادة الأسنان الذكي

نظام عيادة يشغّله ٧ وكلاء ذكاء اصطناعي: وكيل استقبال يسولف مع المريض في تيليقرام، وستة عمّال يشتغلون على الأحداث أو بجدول زمني. كل البيانات وهمية.

## التشغيل محليًا

```bash
cp .env.example .env          # عدّل كلمة السر والمفاتيح
docker compose up -d --build  # db + api + caddy، والـapi يطبّق الهجرات تلقائيًا
docker compose exec api python -m app.seed          # بيانات وهمية (مرة وحدة)
docker compose exec api python -m app.seed --reset  # مسح وإعادة تعبئة (زر إعادة ضبط الديمو)
```

افتح https://localhost للوحة، و https://localhost/api/health للتأكد من الـAPI (المتصفح بيحذرك من الشهادة المحلية، عادي).

## الهيكل

| المسار | المحتوى |
| --- | --- |
| `app/config.py` | الإعدادات من `.env` (اسم النموذج، المفاتيح، المنطقة الزمنية) |
| `app/db/models.py` | الجداول العشرة |
| `app/db/session.py` | `engine` و `SessionLocal` (async) |
| `app/seed.py` | البيانات الوهمية |
| `app/main.py` | تطبيق FastAPI |
| `alembic/` | الهجرات |
| `app/dashboard/` | API اللوحة: مواعيد اليوم، المبالغ المسترجعة، البث اللحظي، محاكاة يوم |
| `web/` | لوحة الموظفين (React + Vite + Tailwind، عربي RTL) |
| `Caddyfile` | HTTPS وتوجيه `/api` و `/telegram` و `/moyasar` للـapi |

## قاعدة البيانات

`patients`، `doctors`، `services`، `appointments`، `waitlist`، `treatment_plans`، `invoices`، `reviews`، `events`، `conversations`.

- الأوقات كلها `timestamptz` بتوقيت UTC، وساعات دوام الأطباء بالتوقيت المحلي (`Asia/Riyadh`).
- أيام الأسبوع بأرقام بايثون: الاثنين = 0 … الأحد = 6.
- `services.doctor_ids` يحدد مين من الأطباء يقدم الخدمة (فاضي = أي طبيب نشط).
- ما يقدر الطبيب ياخذ موعدين نشطين بنفس البداية (فهرس فريد جزئي).
- جدول `events` هو ناقل الأحداث بين الوكلاء ومصدر اللوحة.

بعد تعديل `app/db/models.py`:

```bash
docker compose exec api alembic revision --autogenerate -m "وصف التعديل"
docker compose exec api alembic upgrade head
```

## البيانات الوهمية

٣ أطباء، ١٠ خدمات أسنان، ٥٠ مريض، وحوالي ٣٥٠ موعد (٦٠ يوم قبل و١٤ يوم بعد اليوم)، مع فواتير وتقييمات وخطط علاج وقائمة انتظار. التواريخ تنحسب من تاريخ اليوم، فالديمو دايم طازج.

**تخمينات تحتاج تأكيد:** الأسعار والمدد، الدوام ٤ العصر – ١٠ الليل من الأحد للخميس، وفترات المراجعة (تنظيف كل ٦ شهور، تقويم كل شهر). كلها في أول `app/seed.py`.

## لوحة التحكم

تطوير اللوحة محليًا (الـAPI على المنفذ 8000):

```bash
uvicorn app.main:app --reload          # الـAPI
cd web && npm install && npm run dev   # اللوحة على http://localhost:5173
```

- **مواعيد اليوم:** صف لكل طبيب من بداية الدوام لنهايته، والخط الوردي هو الوقت الحالي. النقطة الوردية على الموعد تعني إن وكيل جابه (قائمة الانتظار أو الاستدعاء).
- **المبالغ المسترجعة (آخر ٣٠ يوم):** مواعيد `source` فيها `waitlist` أو `recall` أو `plan_followup` وما انلغت، وفواتير انسددت بعد ما انرسل لها تذكير (`invoices.reminder_sent_at`). الوكلاء الجدد يكفيهم يحطون `source` الصحيح.
- **نشاط الوكلاء:** يقرأ جدول `events` ويبثه لحظيًا عبر SSE على `/api/dashboard/stream`. نص كل نوع حدث في `web/src/events.ts`، وأي نوع جديد يطلع باسمه لين ينضاف له نص.
- **محاكاة يوم:** يشغّل كل الوكلاء المجدولين مرة وحدة الحين. الوكيل المجدول الجديد يسجّل نفسه بـ`register_simulated_job()` في `app/dashboard/simulate.py`.
- **الحماية:** حط `DASHBOARD_TOKEN` في `.env` على السيرفر، واللوحة بتطلبه مرة وحدة وتحفظه في المتصفح. فاضي = مفتوحة (للتطوير بس).
