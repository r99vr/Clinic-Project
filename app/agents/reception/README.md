# وكيل الاستقبال

الوكيل الوحيد اللي يسولف مع المريض في تيليقرام. يفهم اللهجة ويستدعي أدوات الحجز، والرد دايم بالعربي.

## الملفات

| الملف | وش فيه |
| --- | --- |
| `app/services/booking.py` | منطق الحجز: المواعيد الفاضية، حجز، إلغاء، تأجيل، قائمة الانتظار. كل عملية تكتب حدث في جدول `events`. |
| `app/agents/reception/agent.py` | وكيل Pydantic AI والتعليمات والأدوات (أسماؤها بالإنجليزي). |
| `app/agents/reception/chat.py` | دورة الرسالة الواحدة: يجيب السجل، يشغّل الوكيل، يحفظ المحادثة في `conversations`. |
| `app/agents/reception/faq.py` | أجوبة الأسئلة الشائعة (وهمية، عدّلها). |
| `app/bot/` | بوت aiogram 3: webhook داخل FastAPI، وpolling للتجربة المحلية، وحد الرسايل بالساعة. |
| `scripts/eval_reception.py` | اختبار الـ١٠ رسايل باللهجة على النموذج الحقيقي. |

## الأدوات

`list_services`، `list_doctors`، `find_free_slots`، `book_appointment`، `my_appointments`، `cancel_appointment`، `reschedule_appointment`، `join_waitlist`، `update_my_details`، `clinic_faq`.

## اسم المريض

البوت ما يستخدم اسم حساب تيليقرام أبدًا، يسأل المريض عن اسمه ويحفظه. قبل ما يعطي اسمه يطلع في اللوحة «مراجع جديد» (`patients.name_confirmed = false`)، والحجز وقائمة الانتظار ما يمشون بدون اسم.

## الأحداث اللي يكتبها

`patient_registered`، `appointment_booked`، `appointment_cancelled`، `appointment_rescheduled`، `waitlist_joined`، وكلها بـ `agent='reception'`. وكيل قائمة الانتظار يسمع لـ `appointment_cancelled` و `appointment_rescheduled` (الموعد القديم في `payload.old`).

## تخمينات تحتاج تأكيد (مكتوب جنبها [GUESS] في الكود)

- المواعيد تبدأ كل ٣٠ دقيقة، وأقل وقت قبل الموعد نص ساعة، والحجز مفتوح ٣٠ يوم قدام.
- الصبح ٦–١٢، العصر ١٢–٦، الليل ٦–١٢.
- آخر ٨ رسايل بس تنحفظ في ذاكرة الوكيل.
- كل أجوبة `faq.py` (الموقع، التأمين، سياسة الإلغاء، الرقم) وهمية.
- حد ٣٠ رسالة بالساعة لكل مستخدم (من `.env`).

## التشغيل

```bash
pip install -r requirements-dev.txt
# محليًا بدون رابط عام:
python -m app.bot.polling
# على السيرفر: يشتغل داخل FastAPI ويضبط الـwebhook على PUBLIC_BASE_URL/telegram/webhook
# اختبار اللهجة (يحتاج DEEPSEEK_API_KEY وقاعدة تجربة فيها بيانات وهمية):
python -m scripts.eval_reception
# الاختبارات (Postgres):
TEST_DATABASE_URL=postgresql+psycopg://clinic:clinic@localhost:5432/clinic_test python -m pytest -q
```
