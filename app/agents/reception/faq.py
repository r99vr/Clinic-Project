"""Clinic facts the reception agent may quote.

[GUESS] Everything here is placeholder demo data for a fictional dental
clinic. Replace it with the real answers before the demo.
"""

CLINIC_NAME = "عيادة ASM"  # owner chose this name (21 Dec), same as the Telegram bot

FAQ: dict[str, str] = {
    "location": "السبتية الشرقية، شارع الملك فهد، بجانب صيدلية النهدي. فيه مواقف قدام العيادة.",  # [GUESS]
    "hours": "من الأحد إلى الخميس، من ٤ العصر إلى ١٠ الليل. الجمعة والسبت إجازة.",
    "insurance": "نقبل تأمين بوبا والتعاونية وميدغلف. باقي الشركات اسأل الاستقبال.",  # [GUESS]
    "payment": "الدفع كاش أو مدى أو رابط دفع يوصلك بعد الزيارة.",
    "cancellation_policy": "تقدر تلغي أو تأجل مجانًا قبل الموعد بنص ساعة على الأقل.",  # [GUESS]
    "emergency": "لو عندك ألم شديد أو نزيف أو تورم بالوجه، تعال العيادة وقت الدوام أو روح الطوارئ مباشرة.",
    "children": "نستقبل الأطفال من عمر ٣ سنوات.",  # [GUESS]
    "first_visit": "الزيارة الأولى فيها كشف وأشعة لو احتجت. جيب الهوية وبطاقة التأمين.",  # [GUESS]
    "contact": "رقم العيادة: 0110000000 (رقم وهمي للعرض).",  # [GUESS]
}
