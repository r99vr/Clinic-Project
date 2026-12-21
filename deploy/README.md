# الرفع على السيرفر

عند كل push على `main` تنجح فيه الاختبارات، يبني GitHub Actions الصور ويرفعها لسجل GitHub، ويدخل السيرفر بـSSH ويشغّل `deploy/deploy.sh`.

## أول مرة

1. **السيرفر:** Ubuntu 24.04 بذاكرة ٢ قيقا (`t3.small`) وقرص ٢٠ قيقا، والمنافذ 22 و80 و443 مفتوحة، وعنوان ثابت (Elastic IP).
2. **الدومين:** اسم مجاني من [DuckDNS](https://www.duckdns.org) يأشر على عنوان السيرفر.
3. **التجهيز:** في نافذة أوامر السيرفر:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/r99vr/Clinic-Project/main/deploy/setup.sh -o setup.sh
   sudo bash setup.sh
   ```

   يسألك عن الدومين وتوكن البوت ومفتاح DeepSeek ورقم المدير، ويحفظها في `/opt/clinic/.env` على السيرفر بس.
4. **الربط:** انسخ السطر الطويل اللي يطلع في النهاية وحطه في [secret جديد](https://github.com/r99vr/Clinic-Project/settings/secrets/actions/new) اسمه `DEPLOY_CONFIG`.
5. **التشغيل:** من [صفحة Deploy](https://github.com/r99vr/Clinic-Project/actions/workflows/deploy.yml) اضغط **Run workflow**. أول نشر يعبّي البيانات الوهمية تلقائيًا.

## أوامر تفيدك على السيرفر

```bash
cd /opt/clinic
sudo docker compose ps                                      # حالة الخدمات
sudo docker compose logs --tail 50 api                      # آخر السجلات
sudo docker compose exec api python -m app.seed --reset     # يمسح كل البيانات ويعيد تعبئة الديمو
sudo nano .env && sudo docker compose up -d                 # تعديل الإعدادات
ls /var/backups/clinic                                      # النسخ الاحتياطية اليومية (آخر ٧)
```

لو تغيّر عنوان السيرفر أو انكشف مفتاح النشر: احذف `/home/deploy/deploy_key*`، شغّل `setup.sh` مرة ثانية، وحدّث `DEPLOY_CONFIG`.
