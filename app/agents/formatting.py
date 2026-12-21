"""Arabic wording for dates and times shown to patients."""

from __future__ import annotations

from datetime import datetime

AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
AR_MONTHS = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
]
_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def ar_digits(value: object) -> str:
    return str(value).translate(_DIGITS)


def _period(hour: int) -> str:
    if hour < 12:
        return "الصبح"
    if hour < 15:
        return "الظهر"
    if hour < 18:
        return "العصر"
    if hour < 19:
        return "المغرب"
    return "الليل"


def ar_time(dt_local: datetime) -> str:
    h12 = dt_local.hour % 12 or 12
    clock = f"{h12}:{dt_local.minute:02d}" if dt_local.minute else f"{h12}"
    return f"{ar_digits(clock)} {_period(dt_local.hour)}"


def ar_datetime(dt_local: datetime) -> str:
    """e.g. «الثلاثاء ٢٢ ديسمبر، ٤:٣٠ العصر» (dt must already be clinic-local)."""
    day = AR_DAYS[dt_local.weekday()]
    return f"{day} {ar_digits(dt_local.day)} {AR_MONTHS[dt_local.month - 1]}، {ar_time(dt_local)}"
