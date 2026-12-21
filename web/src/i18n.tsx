import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

export type Lang = "ar" | "en";

const STORAGE_KEY = "clinic-dashboard-lang";

const dict = {
  ar: {
    clinicName: "عيادة ASM",
    pageTitle: "لوحة عيادة ASM",
    switchTo: "English",
    switchToLabel: "Switch to English",
    loading: "نجهّز اللوحة…",
    serverDown: "ما قدرنا نوصل للخادم. تأكد إن الـAPI شغّال.",
    // recovered
    recoveredTitle: (days: number) => `المبالغ اللي رجّعها الوكلاء في آخر ${days} يوم`,
    currency: "ريال",
    recoveredToday: (amount: string) => (
      <>
        منها <b className="font-semibold text-saffron-soft">{amount}</b> ريال اليوم
      </>
    ),
    recoveredNoneToday: "ما فيه مبالغ مسترجعة اليوم للحين",
    recoveredItem: {
      waitlist: "تعبئة المواعيد الملغاة",
      recall: "مرضى رجعوا للمراجعة",
      plan_followup: "خطط علاج اكتملت",
      payment_reminder: "فواتير انسددت بعد التذكير",
    } as Record<string, string>,
    // schedule
    scheduleTitle: "مواعيد اليوم",
    statAppointments: "المواعيد",
    statConfirmed: "مأكّدة",
    statBooked: "تنتظر التأكيد",
    statCancelled: "ملغاة",
    status: {
      booked: "محجوز",
      confirmed: "مأكّد",
      completed: "انتهى",
      cancelled: "ملغي",
      no_show: "ما حضر",
    } as Record<string, string>,
    fromWaitlist: "من قائمة الانتظار",
    fromRecall: "من الاستدعاء",
    fromPlan: "من متابعة العلاج",
    byAgent: "جابه وكيل",
    offToday: "ما فيه دوام اليوم",
    noAppointments: "ما فيه مواعيد محجوزة",
    now: "الحين",
    // appointment details
    price: "السعر",
    invoice: "الفاتورة",
    invoiceStatus: { pending: "تنتظر الدفع", paid: "مدفوعة", failed: "ما تم الدفع", cancelled: "ملغاة" } as Record<
      string,
      string
    >,
    endVisit: "انتهت الزيارة",
    saving: "نسجّل…",
    endVisitHint: "بيرسل وكيل الدفع الفاتورة للمريض في تيليقرام.",
    payAtClinic: "دفع في العيادة",
    payAtClinicHint: "إذا دفع المريض عند الاستقبال، سجّلها هنا.",
    saveFailed: "ما انحفظ التغيير. حدّث الصفحة وجرّب مرة ثانية.",
    close: "إغلاق",
    // feed
    feedTitle: "نشاط الوكلاء",
    link: { live: "مباشر", connecting: "يتصل…", offline: "مفصول" } as Record<string, string>,
    feedEmpty: "أول ما يحجز مريض أو يشتغل وكيل، بيطلع هنا.",
    // simulate
    simulate: "محاكاة يوم",
    simulating: "الوكلاء يشتغلون…",
    simBusy: "فيه محاكاة شغّالة الحين، انتظر ثواني.",
    simDone: (s?: number) => (s !== undefined ? `خلصت المحاكاة في ${s} ثانية` : "خلصت المحاكاة"),
    simFailed: "ما اشتغلت المحاكاة، جرّب مرة ثانية",
    simBadToken: "الرمز غلط، حدّث الصفحة",
    jobNoBot: "متوقف: البوت مو شغّال",
    jobSkipped: "تخطّى",
    jobError: "صار خطأ، شوف سجل الخادم",
    jobSent: (n: number) => `أرسل ${n}`,
    jobFailedCount: (n: number) => `فشل ${n}`,
    jobNeedsCall: (n: number) => `يحتاج اتصال ${n}`,
    jobRan: "اشتغل",
    job: { reminders: "التذكير بالمواعيد", payment: "تذكير الفواتير", recall: "الاستدعاء", plan_followup: "متابعة خطط العلاج" } as Record<
      string,
      string
    >,
    // token
    tokenWrong: "الرمز المحفوظ ما اشتغل. اكتب الرمز الصحيح.",
    tokenAsk: "اكتب رمز اللوحة اللي عند إدارة العيادة.",
    tokenLabel: "رمز اللوحة",
    tokenOpen: "افتح اللوحة",
  },
  en: {
    clinicName: "ASM Clinic",
    pageTitle: "ASM Clinic dashboard",
    switchTo: "العربية",
    switchToLabel: "التبديل إلى العربية",
    loading: "Loading the dashboard…",
    serverDown: "Can't reach the server. Check that the API is running.",
    recoveredTitle: (days: number) => `Revenue the agents brought back in the last ${days} days`,
    currency: "SAR",
    recoveredToday: (amount: string) => (
      <>
        <b className="font-semibold text-saffron-soft">{amount}</b> SAR of it today
      </>
    ),
    recoveredNoneToday: "Nothing recovered today yet",
    recoveredItem: {
      waitlist: "Cancelled slots refilled",
      recall: "Patients back for check-ups",
      plan_followup: "Treatment plans completed",
      payment_reminder: "Invoices paid after a reminder",
    } as Record<string, string>,
    scheduleTitle: "Today's appointments",
    statAppointments: "Appointments",
    statConfirmed: "Confirmed",
    statBooked: "Awaiting confirmation",
    statCancelled: "Cancelled",
    status: {
      booked: "Booked",
      confirmed: "Confirmed",
      completed: "Done",
      cancelled: "Cancelled",
      no_show: "No-show",
    } as Record<string, string>,
    fromWaitlist: "from the waitlist",
    fromRecall: "from a recall",
    fromPlan: "from a plan follow-up",
    byAgent: "Brought in by an agent",
    offToday: "Not working today",
    noAppointments: "No appointments booked",
    now: "Now",
    price: "Price",
    invoice: "Invoice",
    invoiceStatus: { pending: "Awaiting payment", paid: "Paid", failed: "Payment failed", cancelled: "Cancelled" } as Record<
      string,
      string
    >,
    endVisit: "End visit",
    saving: "Saving…",
    endVisitHint: "The payment agent will send the patient their invoice on Telegram.",
    payAtClinic: "Paid at clinic",
    payAtClinicHint: "If the patient paid at the front desk, record it here.",
    saveFailed: "The change wasn't saved. Reload the page and try again.",
    close: "Close",
    feedTitle: "Agent activity",
    link: { live: "Live", connecting: "Connecting…", offline: "Offline" } as Record<string, string>,
    feedEmpty: "Bookings and agent actions show up here as they happen.",
    simulate: "Simulate a day",
    simulating: "Agents at work…",
    simBusy: "A simulation is already running. Give it a few seconds.",
    simDone: (s?: number) => (s !== undefined ? `Simulation finished in ${s}s` : "Simulation finished"),
    simFailed: "The simulation didn't run. Try again.",
    simBadToken: "Wrong token. Reload the page.",
    jobNoBot: "Off: the bot isn't running",
    jobSkipped: "Skipped",
    jobError: "Failed, see the server log",
    jobSent: (n: number) => `${n} sent`,
    jobFailedCount: (n: number) => `${n} failed`,
    jobNeedsCall: (n: number) => `${n} to call`,
    jobRan: "Ran",
    job: { reminders: "Appointment reminders", payment: "Invoice reminders", recall: "Recall", plan_followup: "Treatment plan follow-up" } as Record<
      string,
      string
    >,
    tokenWrong: "The saved token didn't work. Enter the right one.",
    tokenAsk: "Enter the dashboard token from the clinic's management.",
    tokenLabel: "Dashboard token",
    tokenOpen: "Open the dashboard",
  },
};

export type Strings = (typeof dict)["ar"];

interface I18n {
  lang: Lang;
  dir: "rtl" | "ltr";
  t: Strings;
  toggle: () => void;
}

const Ctx = createContext<I18n | null>(null);

function initialLang(): Lang {
  const saved = localStorage.getItem(STORAGE_KEY);
  if (saved === "ar" || saved === "en") return saved;
  const q = new URLSearchParams(location.search).get("lang");
  return q === "en" ? "en" : "ar";
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLang] = useState<Lang>(initialLang);
  const dir = lang === "ar" ? "rtl" : "ltr";

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = dir;
    document.title = dict[lang].pageTitle;
    localStorage.setItem(STORAGE_KEY, lang);
  }, [lang, dir]);

  const value = useMemo<I18n>(
    () => ({ lang, dir, t: dict[lang], toggle: () => setLang((l) => (l === "ar" ? "en" : "ar")) }),
    [lang, dir],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useI18n(): I18n {
  const v = useContext(Ctx);
  if (!v) throw new Error("useI18n outside I18nProvider");
  return v;
}
