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
    // agents
    views: { agents: "الوكلاء", schedule: "المواعيد" },
    viewsLabel: "أقسام اللوحة",
    teamTitle: "فريق العيادة",
    teamMoney: (amount: string, days: number) => (
      <>
        رجّعوا للعيادة <b className="text-2xl font-semibold text-ink">{amount}</b> ريال في آخر {days} يوم
      </>
    ),
    agentState: { working: "يشتغل الحين", waiting: "ينتظر رد", idle: "جاهز", off: "متوقف" },
    agentRole: {
      reception: "يرد على المرضى ويحجز ويلغي ويأجّل المواعيد.",
      reminder: "يذكّر كل مريض بموعده قبل يوم وقبل ساعتين.",
      waitlist: "إذا انلغى موعد، يعرضه على اللي ينتظرون.",
      payment: "يجهّز الفاتورة بعد الزيارة ويتابع الدفع.",
      reviews: "يطلب التقييم بعد الدفع، ويوصّل الشكاوى للمدير.",
      recall: "يرجّع المرضى اللي جا وقت مراجعتهم.",
      plan_followup: "يتابع المرضى اللي ما كمّلوا خطة علاجهم.",
    } as Record<string, string>,
    agentNumbers: {
      messages: "رسائل اليوم",
      booked: "حجوزات اليوم",
      sent: "أرسل اليوم",
      unconfirmed: "تنتظر التأكيد",
      filled: "تعبّى اليوم",
      waiting: "في القائمة",
      paid: "دفعات اليوم",
      pending: "فواتير معلّقة",
      received: "تقييمات اليوم",
      rating: "المتوسط",
      due: "جا وقتهم",
      plans: "خطط مستمرة",
    } as Record<string, string>,
    openAgent: (name: string) => `سجل وكيل ${name}`,
    agentLogEmpty: "ما سوّى شي للحين.",
    replyingTo: (name: string) => `يرد على ${name}`,
    openChats: "المحادثات",
    chatsTitle: "محادثات الاستقبال",
    chatsEmpty: "أول ما يراسل مريض العيادة، تشوف كلامه ورد الوكيل هنا.",
    chatPatient: "المريض",
    typing: "الوكيل يكتب",
    chainTitle: "من وكيل لوكيل",
    chainEmpty: "أول ما يتحرك موعد، تشوف هنا كيف ينتقل شغله بين الوكلاء.",
    chainAbout: (who: string, what: string) => `موعد ${who}: ${what}`,
    chainOthers: "مواعيد ثانية",
    chainEarlier: (n: number) => `قبلها ${n}`,
    chainRefilled: (amount: string) => `رجع ${amount} ريال`,
    chainNext: {
      offer: "ننتظر أول واحد يقبل",
      search: "يدوّر مين ينتظر موعد",
      invoice: "يجهّز الفاتورة",
      payment: "ننتظر الدفع",
      confirm: "ننتظر التأكيد",
      review: "ننتظر التقييم",
    },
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
    endVisitHint: "بيجهّز وكيل الدفع الفاتورة للمريض.",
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
    views: { agents: "Agents", schedule: "Appointments" },
    viewsLabel: "Dashboard sections",
    teamTitle: "The clinic team",
    teamMoney: (amount: string, days: number) => (
      <>
        Brought back <b className="text-2xl font-semibold text-ink">{amount}</b> SAR in the last {days} days
      </>
    ),
    agentState: { working: "Working now", waiting: "Awaiting replies", idle: "Ready", off: "Off" },
    agentRole: {
      reception: "Answers patients, and books, cancels and moves appointments.",
      reminder: "Reminds every patient a day ahead and two hours ahead.",
      waitlist: "Offers a cancelled slot to patients who are waiting.",
      payment: "Prepares the invoice after the visit and follows up on payment.",
      reviews: "Asks for a rating after payment and passes complaints to the manager.",
      recall: "Brings back patients who are due for a check-up.",
      plan_followup: "Follows up with patients who haven't finished their treatment plan.",
    } as Record<string, string>,
    agentNumbers: {
      messages: "Messages today",
      booked: "Booked today",
      sent: "Sent today",
      unconfirmed: "Unconfirmed",
      filled: "Refilled today",
      waiting: "On the list",
      paid: "Paid today",
      pending: "Unpaid invoices",
      received: "Ratings today",
      rating: "Average",
      due: "Due now",
      plans: "Active plans",
    } as Record<string, string>,
    openAgent: (name: string) => `${name} agent log`,
    agentLogEmpty: "Nothing done yet.",
    replyingTo: (name: string) => `Replying to ${name}`,
    openChats: "Chats",
    chatsTitle: "Reception chats",
    chatsEmpty: "When a patient writes to the clinic, their words and the agent's reply show up here.",
    chatPatient: "Patient",
    typing: "The agent is typing",
    chainTitle: "From agent to agent",
    chainEmpty: "When an appointment changes, you'll see its work pass between the agents here.",
    chainAbout: (who: string, what: string) => `${who}: ${what}`,
    chainOthers: "Other appointments",
    chainEarlier: (n: number) => `${n} earlier`,
    chainRefilled: (amount: string) => `${amount} SAR recovered`,
    chainNext: {
      offer: "Waiting for the first yes",
      search: "Looking for someone waiting",
      invoice: "Preparing the invoice",
      payment: "Waiting for payment",
      confirm: "Waiting for a confirmation",
      review: "Waiting for a rating",
    },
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
    endVisitHint: "The payment agent will prepare the patient's invoice.",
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
