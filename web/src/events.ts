import type { AgentEvent } from "./api";
import { sar, when } from "./format";

export const AGENTS: Record<string, { name: string; color: string }> = {
  reception: { name: "الاستقبال", color: "#12302f" },
  waitlist: { name: "قائمة الانتظار", color: "#d6456b" },
  reminder: { name: "التذكير", color: "#b7791f" },
  recall: { name: "الاستدعاء", color: "#7a4fb5" },
  followup: { name: "متابعة العلاج", color: "#4f7d1a" },
  plan_followup: { name: "متابعة العلاج", color: "#4f7d1a" },
  payment: { name: "الدفع", color: "#2f6fb0" },
  reviews: { name: "التقييمات", color: "#1e9e78" },
  dashboard: { name: "اللوحة", color: "#687d7b" },
};

export const agentMeta = (agent: string) => AGENTS[agent] ?? { name: agent, color: "#687d7b" };

export type Tone = "good" | "bad" | "neutral" | "money";

export interface Described {
  text: string;
  tone: Tone;
  /** Refetch the schedule / money panels when this lands. */
  touchesSchedule?: boolean;
  /** Hide noisy bookkeeping events from the feed. */
  hidden?: boolean;
}

const PERIOD: Record<string, string> = { morning: "الصبح", afternoon: "العصر", evening: "المسا" };

export function describe(e: AgentEvent, today: string): Described {
  const p = e.payload ?? {};
  const who = e.patient ?? "مريض";
  const service = p.service_name ?? p.service ?? e.service ?? "موعد";
  const at = when(p.starts_at ?? e.starts_at, today);
  const doctor = p.doctor_name ?? p.doctor ?? e.doctor;
  const withDoctor = doctor ? ` مع ${doctor}` : "";

  switch (e.type) {
    case "patient_registered":
      return { text: `${who} سجّل في البوت لأول مرة`, tone: "neutral" };
    case "appointment_booked":
      return { text: `${who} حجز ${service} ${at}${withDoctor}`, tone: "good", touchesSchedule: true };
    case "appointment_cancelled": {
      const byButton = p.source === "reminder_button" ? " من زر التذكير" : "";
      return { text: `${who} ألغى ${service} ${at}${byButton}`, tone: "bad", touchesSchedule: true };
    }
    case "appointment_rescheduled":
      return {
        text: `${who} أجّل موعده إلى ${when(p.new?.starts_at, today)}`,
        tone: "neutral",
        touchesSchedule: true,
      };
    case "appointment_confirmed":
      return { text: `${who} أكّد حضوره ${at}`, tone: "good", touchesSchedule: true };
    case "waitlist_joined": {
      const period = p.preferred_period ? ` (يفضّل ${PERIOD[p.preferred_period] ?? p.preferred_period})` : "";
      return { text: `${who} انضم لقائمة الانتظار${period}`, tone: "neutral" };
    }
    case "waitlist_offer_sent": {
      const n = (p.waitlist_ids as unknown[] | undefined)?.length ?? 0;
      const round = p.round && p.round > 1 ? ` (الجولة ${p.round})` : "";
      return { text: `عرض الموعد الفاضي ${at} على ${n} من قائمة الانتظار${round}`, tone: "neutral" };
    }
    case "waitlist_offer_declined":
      return { text: `${who} اعتذر عن الموعد المعروض`, tone: "neutral" };
    case "waitlist_offer_expired":
      return { text: "ما رد أحد خلال ١٥ دقيقة، ننتقل للي بعدهم", tone: "neutral" };
    case "waitlist_slot_filled": {
      const mins = p.minutes_to_fill;
      const fast = typeof mins === "number" ? ` خلال ${mins} دقيقة` : "";
      return {
        text: `تعبّى الموعد الملغي: ${who} أخذ ${service}${fast}`,
        tone: "money",
        touchesSchedule: true,
      };
    }
    case "waitlist_slot_unfilled":
      return { text: `الموعد الملغي ${at} ما تعبّى من القائمة`, tone: "bad" };
    case "reminder_sent":
      return {
        text: `ذكّر ${who} بموعده ${at} (${p.kind === "2h" ? "قبل ساعتين" : "قبل يوم"})`,
        tone: "neutral",
      };
    case "reminder_failed":
      return { text: `ما وصل التذكير لـ${who}`, tone: "bad" };
    case "invoice_paid":
      return {
        text: `${who} دفع ${sar(Number(p.amount_sar ?? 0))} ريال`,
        tone: "money",
        touchesSchedule: true,
      };
    case "review_requested":
      return { text: `طلب من ${who} يقيّم زيارته`, tone: "neutral" };
    case "review_received":
      return {
        text: `${who} قيّم الزيارة ${"★".repeat(p.rating ?? 0)}${"☆".repeat(5 - (p.rating ?? 0))}`,
        tone: (p.rating ?? 0) >= 4 ? "good" : "bad",
      };
    case "review_google_link_sent":
      return { text: `أرسل لـ${who} رابط التقييم في قوقل`, tone: "good" };
    case "review_manager_alerted":
      return { text: `ملاحظة ${who} راحت للمدير بشكل خاص`, tone: "bad" };
    case "review_skipped":
      return { text: "", tone: "neutral", hidden: true };
    case "day_simulation_started":
      return { text: "بدأت محاكاة يوم كامل", tone: "neutral" };
    case "day_simulated": {
      const jobs = (p.jobs as { label: string; status: string; result?: any }[] | undefined) ?? [];
      const ran = jobs.filter((j) => j.status === "ok").map((j) => j.label);
      return {
        text: ran.length ? `انتهت المحاكاة: اشتغل ${ran.join("، ")}` : "انتهت المحاكاة",
        tone: "neutral",
        touchesSchedule: true,
      };
    }
    default:
      return { text: e.type.replaceAll("_", " "), tone: "neutral" };
  }
}
