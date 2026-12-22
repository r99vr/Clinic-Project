import type { AgentEvent } from "./api";
import { sar, when } from "./format";
import type { Lang } from "./i18n";

/** `color` is for marks and text on white; `fill` is a step darker, for white text on top. */
const AGENTS: Record<string, { ar: string; en: string; color: string; fill: string }> = {
  reception: { ar: "الاستقبال", en: "Reception", color: "#12302f", fill: "#12302f" },
  waitlist: { ar: "قائمة الانتظار", en: "Waitlist", color: "#d6456b", fill: "#bd3459" },
  reminder: { ar: "التذكير", en: "Reminders", color: "#b7791f", fill: "#935d0f" },
  recall: { ar: "الاستدعاء", en: "Recall", color: "#7a4fb5", fill: "#6b42a3" },
  plan_followup: { ar: "متابعة العلاج", en: "Plan follow-up", color: "#4f7d1a", fill: "#456e16" },
  payment: { ar: "الدفع", en: "Payments", color: "#2f6fb0", fill: "#285f97" },
  reviews: { ar: "التقييمات", en: "Reviews", color: "#1e9e78", fill: "#14775a" },
  dashboard: { ar: "اللوحة", en: "Dashboard", color: "#687d7b", fill: "#566967" },
};

export const agentMeta = (agent: string, lang: Lang) => {
  const a = AGENTS[agent];
  return a ? { name: a[lang], color: a.color, fill: a.fill } : { name: agent, color: "#687d7b", fill: "#566967" };
};

export type Tone = "good" | "bad" | "neutral" | "money";

export interface Described {
  text: string;
  tone: Tone;
  /** Refetch the schedule / money panels when this lands. */
  touchesSchedule?: boolean;
  /** Hide noisy bookkeeping events from the feed. */
  hidden?: boolean;
}

const PERIOD: Record<Lang, Record<string, string>> = {
  ar: { morning: "الصبح", afternoon: "العصر", evening: "المسا" },
  en: { morning: "mornings", afternoon: "afternoons", evening: "evenings" },
};

/** Unicode isolate, so an Arabic name inside English text (or the reverse) keeps its own direction. */
const iso = (s: string) => `\u2068${s}\u2069`;

const stars = (n: number) => "★".repeat(n) + "☆".repeat(Math.max(0, 5 - n));

export function describe(e: AgentEvent, today: string, lang: Lang): Described {
  const p = e.payload ?? {};
  const ar = lang === "ar";
  const who = e.patient ? iso(e.patient) : ar ? "مريض" : "A patient";
  const svc = p.service_name ?? p.service ?? e.service;
  const service = svc ? iso(svc) : ar ? "موعد" : "an appointment";
  const at = when(p.starts_at ?? e.starts_at, today, lang);
  const doctor = p.doctor_name ?? p.doctor ?? e.doctor;
  const withDoctor = doctor ? (ar ? ` مع ${iso(doctor)}` : ` with ${iso(doctor)}`) : "";
  const L = (arText: string, enText: string) => (ar ? arText : enText);

  switch (e.type) {
    case "patient_registered":
      return { text: L(`${who} سجّل في البوت لأول مرة`, `${who} joined the bot`), tone: "neutral" };
    case "appointment_booked": {
      const via =
        p.source === "recall"
          ? L(" بعد رسالة الاستدعاء", " after a recall message")
          : p.source === "plan_followup"
            ? L(" بعد متابعة خطة العلاج", " after a plan follow-up")
            : "";
      return {
        text: L(`${who} حجز ${service} ${at}${withDoctor}${via}`, `${who} booked ${service} ${at}${withDoctor}${via}`),
        tone: via ? "money" : "good",
        touchesSchedule: true,
      };
    }
    case "appointment_cancelled": {
      const byButton = p.source === "reminder_button" ? L(" من زر التذكير", " from the reminder button") : "";
      return {
        text: L(`${who} ألغى ${service} ${at}${byButton}`, `${who} cancelled ${service} ${at}${byButton}`),
        tone: "bad",
        touchesSchedule: true,
      };
    }
    case "appointment_rescheduled": {
      const to = when(p.new?.starts_at, today, lang);
      return {
        text: L(`${who} أجّل موعده إلى ${to}`, `${who} moved their appointment to ${to}`),
        tone: "neutral",
        touchesSchedule: true,
      };
    }
    case "appointment_confirmed":
      return {
        text: L(`${who} أكّد حضوره ${at}`, `${who} confirmed for ${at}`),
        tone: "good",
        touchesSchedule: true,
      };
    case "waitlist_joined": {
      const pp = p.preferred_period ? PERIOD[lang][p.preferred_period] ?? p.preferred_period : null;
      return {
        text: pp
          ? L(`${who} انضم لقائمة الانتظار (يفضّل ${pp})`, `${who} joined the waitlist (prefers ${pp})`)
          : L(`${who} انضم لقائمة الانتظار`, `${who} joined the waitlist`),
        tone: "neutral",
      };
    }
    case "waitlist_offer_sent": {
      const n = (p.waitlist_ids as unknown[] | undefined)?.length ?? 0;
      const round = p.round && p.round > 1 ? L(` (الجولة ${p.round})`, ` (round ${p.round})`) : "";
      return {
        text: L(
          `عرض الموعد الفاضي ${at} على ${n} من قائمة الانتظار${round}`,
          `Offered the open slot ${at} to ${n} on the waitlist${round}`,
        ),
        tone: "neutral",
      };
    }
    case "waitlist_offer_declined":
      return { text: L(`${who} اعتذر عن الموعد المعروض`, `${who} passed on the offered slot`), tone: "neutral" };
    case "waitlist_offer_expired":
      return {
        text: L("ما رد أحد خلال ١٥ دقيقة، ننتقل للي بعدهم", "No reply in 15 minutes, moving to the next patients"),
        tone: "neutral",
      };
    case "waitlist_slot_filled": {
      const mins = p.minutes_to_fill;
      const fast =
        typeof mins !== "number"
          ? ""
          : mins < 1
            ? L(" خلال أقل من دقيقة", " in under a minute")
            : L(` خلال ${mins} دقيقة`, ` in ${mins} min`);
      return {
        text: L(`تعبّى الموعد الملغي: ${who} أخذ ${service}${fast}`, `Cancelled slot refilled: ${who} took ${service}${fast}`),
        tone: "money",
        touchesSchedule: true,
      };
    }
    case "waitlist_slot_unfilled":
      return {
        text: L(`الموعد الملغي ${at} ما تعبّى من القائمة`, `The cancelled slot ${at} wasn't refilled`),
        tone: "bad",
      };
    case "reminder_sent": {
      const ahead = p.kind === "2h" ? L("قبل ساعتين", "2 hours ahead") : L("قبل يوم", "a day ahead");
      return {
        text: L(`ذكّر ${who} بموعده ${at} (${ahead})`, `Reminded ${who} of their visit ${at} (${ahead})`),
        tone: "neutral",
      };
    }
    case "reminder_failed":
      return { text: L(`ما وصل التذكير لـ${who}`, `The reminder didn't reach ${who}`), tone: "bad" };
    case "recall_sent":
      return {
        text: L(`راسل ${who}: جا وقت ${service}`, `Wrote to ${who}: time for ${service}`),
        tone: "neutral",
      };
    case "plan_followup_sent":
      return {
        text: L(`ذكّر ${who} بالخطوة الجاية في خطته: ${service}`, `Reminded ${who} of the next step in their plan: ${service}`),
        tone: "neutral",
      };
    case "recall_failed":
    case "plan_followup_failed":
      return { text: L(`ما وصلت الرسالة لـ${who}`, `The message didn't reach ${who}`), tone: "bad" };
    case "recall_needs_call":
    case "plan_followup_needs_call": {
      // `no_telegram` only means this demo can't write to them, so it isn't shown as a reason.
      const why = p.reason === "no_booking" ? L(" (ما حجز بعد الرسايل)", " (no booking after our messages)") : "";
      return {
        text: L(`${who} يحتاج اتصال بخصوص ${service}${why}`, `Call ${who} about ${service}${why}`),
        tone: "neutral",
      };
    }
    case "recall_snoozed":
    case "plan_followup_snoozed":
      return { text: L(`${who} طلب نذكّره بعدين بـ${service}`, `${who} asked to be reminded later about ${service}`), tone: "neutral" };
    case "plan_step_done":
      return { text: L(`${who} خلّص خطوة من خطته: ${service}`, `${who} finished a plan step: ${service}`), tone: "good" };
    case "plan_completed":
      return { text: L(`${who} أكمل خطة العلاج «${p.title}»`, `${who} completed the treatment plan "${iso(p.title ?? "")}"`), tone: "good" };
    case "visit_completed":
      return {
        text: L(`انتهت زيارة ${who}: ${service}${withDoctor}`, `${who}'s visit ended: ${service}${withDoctor}`),
        tone: "good",
        touchesSchedule: true,
      };
    case "invoice_created":
      return { text: "", tone: "neutral", hidden: true, touchesSchedule: true };
    case "invoice_sent": {
      const amount = sar(Number(p.amount_sar ?? 0));
      return {
        text: L(`أرسل لـ${who} فاتورة بـ${amount} ريال`, `Sent ${who} an invoice for ${amount} SAR`),
        tone: "neutral",
      };
    }
    case "invoice_send_failed": {
      const amount = sar(Number(p.amount_sar ?? 0));
      // Nobody to send it to in the demo: the invoice exists, and we don't claim it was sent.
      if (p.reason === "no_telegram")
        return { text: L(`جهّز فاتورة ${who}: ${amount} ريال`, `Prepared ${who}'s invoice: ${amount} SAR`), tone: "neutral" };
      return { text: L(`ما وصلت الفاتورة لـ${who}`, `The invoice didn't reach ${who}`), tone: "bad" };
    }
    case "payment_reminder_sent": {
      const amount = sar(Number(p.amount_sar ?? 0));
      return {
        text: L(`ذكّر ${who} بفاتورة ${amount} ريال`, `Reminded ${who} about a ${amount} SAR invoice`),
        tone: "neutral",
      };
    }
    case "payment_reminder_failed":
      return {
        text: L(`ما وصل تذكير الفاتورة لـ${who}`, `The invoice reminder didn't reach ${who}`),
        tone: "bad",
      };
    case "invoice_paid": {
      const amount = sar(Number(p.amount_sar ?? 0));
      return {
        text:
          p.method === "clinic"
            ? L(`${who} دفع ${amount} ريال في العيادة`, `${who} paid ${amount} SAR at the clinic`)
            : L(`${who} دفع ${amount} ريال`, `${who} paid ${amount} SAR`),
        tone: "money",
        touchesSchedule: true,
      };
    }
    case "review_requested":
      if (p.sent === false)
        return { text: L(`ما وصل طلب التقييم لـ${who}`, `The review request didn't reach ${who}`), tone: "bad" };
      return { text: L(`طلب من ${who} يقيّم زيارته`, `Asked ${who} to rate their visit`), tone: "neutral" };
    case "review_received":
      return {
        text: L(`${who} قيّم الزيارة ${stars(p.rating ?? 0)}`, `${who} rated the visit ${stars(p.rating ?? 0)}`),
        tone: (p.rating ?? 0) >= 4 ? "good" : "bad",
      };
    case "review_google_link_sent":
      return { text: L(`أرسل لـ${who} رابط التقييم في قوقل`, `Sent ${who} the Google review link`), tone: "good" };
    case "review_manager_alerted":
      return {
        text: L(`ملاحظة ${who} راحت للمدير بشكل خاص`, `${who}'s feedback went privately to the manager`),
        tone: "bad",
      };
    case "review_skipped":
      return { text: "", tone: "neutral", hidden: true };
    case "day_simulation_started":
      return { text: L("بدأت محاكاة يوم كامل", "Started a full-day simulation"), tone: "neutral" };
    case "day_simulated": {
      const jobs = (p.jobs as { name: string; label: string; status: string }[] | undefined) ?? [];
      const ran = jobs.filter((j) => j.status === "ok").map((j) => (ar ? j.label : agentMeta(j.name === "reminders" ? "reminder" : j.name, lang).name));
      return {
        text: ran.length
          ? L(`انتهت المحاكاة: اشتغل ${ran.join("، ")}`, `Simulation finished: ran ${ran.join(", ")}`)
          : L("انتهت المحاكاة", "Simulation finished"),
        tone: "neutral",
        touchesSchedule: true,
      };
    }
    default:
      return { text: e.type.replaceAll("_", " "), tone: "neutral" };
  }
}
