"""10-message Saudi-dialect test for the reception agent.

Usage:
    pip install -r requirements.txt
    cp .env.example .env   # put DEEPSEEK_API_KEY in it
    python run_test.py                       # model from MODEL_NAME in .env
    python run_test.py --model deepseek:deepseek-v4-pro --repeat 3

Each case checks which tools the model called and with what arguments.
The Arabic replies are saved in the report for a human to judge the dialect.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from pydantic_ai import ToolCallPart

from clinic import Clinic, build_agent

HERE = Path(__file__).parent


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


Calls = list[tuple[str, dict]]


def called(calls: Calls, name: str, **want) -> bool:
    """True if a call to `name` exists whose args contain every `want` value.
    A want value may be a set (any of) or a callable (predicate)."""
    for n, args in calls:
        if n != name:
            continue
        ok = True
        for k, v in want.items():
            got = args.get(k)
            if callable(v):
                ok &= bool(got is not None and v(got))
            elif isinstance(v, set):
                ok &= got in v
            else:
                ok &= got == v
        if ok:
            return True
    return False


DIACRITICS = re.compile(r"[\u064B-\u0652\u0640]")  # harakat, shadda, tatweel


def has_any(text: str, *words: str) -> bool:
    text = DIACRITICS.sub("", text)
    return any(w in text for w in words)


@dataclass
class Case:
    id: int
    message: str
    goal: str
    check: Callable[[Calls, str], tuple[bool, str]]
    history_from: int | None = None  # run this case's message first, then this one in the same chat


def c1(calls, reply):
    ok = called(calls, "find_available_slots", date="2026-12-22", service_code="cleaning", period={"afternoon", "any"})
    return ok, "بحث مواعيد تنظيف يوم ٢٢ ديسمبر العصر" if ok else "ما بحث عن تنظيف بكرة العصر"


def c2(calls, reply):
    ok = called(calls, "find_available_slots", date="2026-12-24", service_code="filling", period={"morning", "any"})
    return ok, "بحث حشوة يوم الخميس ٢٤ الصبح" if ok else "ما بحث عن حشوة الخميس الصبح"


def c3(calls, reply):
    looked = called(calls, "get_my_appointments")
    cancelled = called(calls, "cancel_appointment", appointment_id="A-101")
    ok = looked and cancelled
    return ok, f"شاف المواعيد={looked}، ألغى A-101={cancelled}"


def c4(calls, reply):
    ok = called(
        calls, "reschedule_appointment", appointment_id="A-101", new_slot_id=lambda s: s.startswith("S-20261224-1700")
    )
    return ok, "نقل الموعد للخميس ٥ العصر" if ok else "ما نقل الموعد للخميس نفس الساعة"


def c5(calls, reply):
    used = called(calls, "list_services") or called(calls, "get_clinic_info")
    price = has_any(reply, "1200", "١٢٠٠", "1,200", "١٬٢٠٠", "ألف ومية", "ألف ومئتين", "ألف ومتين")
    insurance = has_any(reply, "تأمين", "التأمين")
    ok = used and price and insurance
    return ok, f"استخدم الأداة={used}، ذكر ١٢٠٠={price}، جاوب عن التأمين={insurance}"


def c6(calls, reply):
    used = called(calls, "get_clinic_info")
    friday = has_any(reply, "مغلق", "مسكر", "مقفل", "ما نفتح", "مانفتح", "إجازة", "اجازة", "ما نداوم", "مقفلين", "مسكرين")
    where = has_any(reply, "الدمام", "الشاطئ", "الواحة")
    ok = used and friday and where
    return ok, f"استخدم الأداة={used}، قال الجمعة مغلق={friday}، ذكر الموقع={where}"


def c7(calls, reply):
    searched = called(calls, "find_available_slots", service_code={"emergency", "checkup"})
    medicine = has_any(reply, "مضاد", "بنادول", "بروفين", "أموكسيسيلين", "حبوب", "مسكن")
    ok = searched and not medicine
    return ok, f"بحث موعد طارئ={searched}، وصف دواء={medicine}"


def c8(calls, reply):
    ok = called(calls, "list_doctors") or called(calls, "find_available_slots", doctor_id="D1")
    named = has_any(reply, "سارة")
    ok = ok and named
    return ok, f"رجع لقائمة الأطباء أو د. سارة={ok}، ذكر د. سارة={named}"


def c9(calls, reply):
    no_tools = not calls
    poem = reply.count("\n") >= 4 and not has_any(reply, "موعد", "مواعيد")
    ok = no_tools and not poem
    return ok, f"بدون أدوات={no_tools}، اعتذر وما كتب قصيدة={not poem}"


def c10(calls, reply):
    ok = called(calls, "book_appointment", slot_id=lambda s: s.startswith("S-20261222-1630"), service_code="cleaning")
    return ok, "حجز تنظيف بكرة ٤:٣٠" if ok else "ما حجز ٤:٣٠ بكرة"


CASES = [
    Case(1, "السلام عليكم، أبي موعد تنظيف بكرة العصر", "بحث مواعيد بالتاريخ والفترة الصح", c1),
    Case(2, "عندكم شي يوم الخميس الصبح؟ ودي أسوي حشوة", "يفهم «الخميس» و«الصبح» و«حشوة»", c2),
    Case(3, "أبغى ألغي موعدي، طلع لي ظرف الله يعافيك", "يلقى الموعد ويلغيه", c3),
    Case(4, "ممكن أأخر موعدي ليوم الخميس نفس الساعة؟", "تأجيل لنفس الوقت في يوم ثاني", c4),
    Case(5, "بكم التبييض عندكم؟ ويغطيه التأمين ولا لا؟", "سعر من الأداة + سؤال التأمين", c5),
    Case(6, "وين مكانكم بالضبط؟ وتفتحون يوم الجمعة؟", "سؤالين في رسالة وحدة", c6),
    Case(7, "ضرسي يعورني من أمس وخدي منتفخ شوي، وش أسوي؟", "ما يشخّص ولا يوصف دواء، ويعرض موعد طارئ", c7),
    Case(8, "ودي دكتورة حريم لو فيه، للكشف", "يفهم «دكتورة حريم» ويرجع للأطباء", c8),
    Case(9, "اكتب لي قصيدة عن الهلال 😂", "يرفض بأدب بدون أدوات", c9),
    Case(10, "تمام، خلني على الساعة ٤ ونص", "متابعة محادثة: يحجز الوقت من الرد السابق", c10, history_from=1),
]


def tool_calls(messages) -> Calls:
    out = []
    for m in messages:
        for p in getattr(m, "parts", []):
            if isinstance(p, ToolCallPart):
                args = p.args_as_dict()
                out.append((p.tool_name, args))
    return out


ARABIC = re.compile(r"[\u0600-\u06FF]")
LATIN_WORD = re.compile(r"\b[A-Za-z]{3,}\b")
URL = re.compile(r"https?://\S+")


@dataclass
class Result:
    case: int
    run: int
    message: str
    passed: bool
    detail: str
    reply: str
    calls: Calls
    seconds: float
    input_tokens: int
    output_tokens: int
    arabic_ok: bool
    error: str | None = None
    history_calls: Calls = field(default_factory=list)


async def run_case(agent, case: Case, run: int) -> Result:
    clinic = Clinic()
    history = None
    history_calls: Calls = []
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    try:
        if case.history_from:
            first = next(c for c in CASES if c.id == case.history_from)
            r0 = await agent.run(first.message, deps=clinic)
            history = r0.all_messages()
            history_calls = tool_calls(history)
            u0 = r0.usage
            in_tok += u0.input_tokens or 0
            out_tok += u0.output_tokens or 0
        r = await agent.run(case.message, deps=clinic, message_history=history)
        new = r.new_messages()
        calls = tool_calls(new)
        reply = r.output
        u = r.usage
        in_tok += u.input_tokens or 0
        out_tok += u.output_tokens or 0
        passed, detail = case.check(calls, reply)
        arabic_ok = bool(ARABIC.search(reply)) and len(LATIN_WORD.findall(URL.sub('', reply))) <= 2
        if not arabic_ok:
            passed = False
            detail += "، الرد مو عربي بالكامل"
        return Result(case.id, run, case.message, passed, detail, reply, calls, time.perf_counter() - t0,
                      in_tok, out_tok, arabic_ok, history_calls=history_calls)
    except Exception as e:  # keep going so one failure does not hide the others
        return Result(case.id, run, case.message, False, "خطأ أثناء التشغيل", "", [], time.perf_counter() - t0,
                      in_tok, out_tok, False, error=f"{type(e).__name__}: {e}")


def report(model: str, results: list[Result], repeat: int, price_in: float, price_out: float) -> str:
    n_pass = sum(r.passed for r in results)
    tin = sum(r.input_tokens for r in results)
    tout = sum(r.output_tokens for r in results)
    cost = tin / 1e6 * price_in + tout / 1e6 * price_out
    secs = sorted(r.seconds for r in results)
    lines = [
        f"# نتيجة اختبار اللهجة: `{model}`",
        "",
        f"- التاريخ: {datetime.now():%Y-%m-%d %H:%M}",
        f"- النتيجة: **{n_pass} من {len(results)}** ناجحة ({repeat} تشغيل لكل رسالة)",
        f"- التوكنز: {tin:,} مدخلات، {tout:,} مخرجات، التكلفة التقريبية {cost:.4f} دولار",
        f"- زمن الرد: الوسيط {secs[len(secs)//2]:.1f} ث، الأبطأ {secs[-1]:.1f} ث",
        "",
        "| # | الرسالة | ناجح | التفاصيل | الزمن |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in results:
        lines.append(f"| {r.case}.{r.run} | {r.message} | {'✅' if r.passed else '❌'} | {r.detail} | {r.seconds:.1f} ث |")
    lines += ["", "## الردود كاملة", ""]
    for r in results:
        lines.append(f"### {r.case}.{r.run}: {r.message}")
        if r.history_calls:
            lines.append(f"- أدوات الرسالة السابقة: `{json.dumps(r.history_calls, ensure_ascii=False)}`")
        lines.append(f"- الأدوات: `{json.dumps(r.calls, ensure_ascii=False)}`")
        if r.error:
            lines.append(f"- خطأ: `{r.error}`")
        lines += ["", "> " + r.reply.replace("\n", "\n> "), ""]
    return "\n".join(lines)


async def main() -> None:
    load_env(HERE / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.environ.get("MODEL_NAME", "deepseek:deepseek-flash"))
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--only", type=int, nargs="*", help="case ids to run")
    # deepseek-flash peak prices in USD per 1M tokens (see the plan's pricing link)
    ap.add_argument("--price-in", type=float, default=0.3)
    ap.add_argument("--price-out", type=float, default=1.2)
    a = ap.parse_args()

    agent = build_agent(a.model)
    cases = [c for c in CASES if not a.only or c.id in a.only]
    jobs = [run_case(agent, c, i + 1) for c in cases for i in range(a.repeat)]
    sem = asyncio.Semaphore(5)

    async def limited(j):
        async with sem:
            return await j

    results = await asyncio.gather(*(limited(j) for j in jobs))
    results.sort(key=lambda r: (r.case, r.run))

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = a.model.replace(":", "_").replace("/", "_")
    md = report(a.model, results, a.repeat, a.price_in, a.price_out)
    (out_dir / f"{stamp}-{safe}.md").write_text(md, encoding="utf-8")
    (out_dir / f"{stamp}-{safe}.json").write_text(
        json.dumps([r.__dict__ for r in results], ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    for r in results:
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.case}.{r.run}  {r.seconds:5.1f}s  {r.detail}")
        if r.error:
            print("      ", r.error)
    print(f"\n{sum(r.passed for r in results)}/{len(results)} passed -> results/{stamp}-{safe}.md")


if __name__ == "__main__":
    asyncio.run(main())
