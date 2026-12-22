import type { Lang } from "./i18n";

const LOCALE: Record<Lang, string> = { ar: "ar-SA-u-ca-gregory-nu-latn", en: "en-GB" };

export const sar = (n: number) =>
  new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(n);

/** "2026-12-21T17:30+03:00" -> minutes since local midnight (clinic time, as sent). */
export const minutesOfDay = (iso: string) => {
  const [h, m] = iso.slice(11, 16).split(":").map(Number);
  return h * 60 + m;
};

const suffix = (h: number, lang: Lang) =>
  lang === "ar" ? (h < 12 ? "ص" : "م") : h < 12 ? " AM" : " PM";

/** 17:30 -> "5:30م" / "5:30 PM" */
export const clock12 = (iso: string, lang: Lang) => {
  const [h, m] = iso.slice(11, 16).split(":").map(Number);
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${String(m).padStart(2, "0")}${suffix(h, lang)}`;
};

export const hourLabel = (h: number, lang: Lang) => `${h % 12 === 0 ? 12 : h % 12}${suffix(h, lang)}`;

const fmt = (lang: Lang, opts: Intl.DateTimeFormatOptions, d: number | Date) =>
  new Intl.DateTimeFormat(LOCALE[lang], { ...opts, timeZone: "UTC" }).format(d);

export const longDate = (isoDate: string, lang: Lang) =>
  fmt(lang, { weekday: "long", day: "numeric", month: "long" }, new Date(`${isoDate.slice(0, 10)}T00:00:00Z`));

/** Day word relative to `today` (YYYY-MM-DD) for an ISO local datetime. */
export const dayWord = (iso: string, today: string, lang: Lang) => {
  const d = Date.parse(`${iso.slice(0, 10)}T00:00:00Z`);
  const t = Date.parse(`${today}T00:00:00Z`);
  const diff = Math.round((d - t) / 86_400_000);
  const words = lang === "ar" ? ["أمس", "اليوم", "بكرة"] : ["yesterday", "today", "tomorrow"];
  if (diff >= -1 && diff <= 1) return words[diff + 1];
  if (diff > 1 && diff < 7) return (lang === "en" ? "on " : "") + fmt(lang, { weekday: "long" }, d);
  return (lang === "en" ? "on " : "") + fmt(lang, { day: "numeric", month: "long" }, d);
};

export const when = (iso: string | null | undefined, today: string, lang: Lang) => {
  if (!iso) return "";
  return lang === "ar"
    ? `${dayWord(iso, today, lang)} ${clock12(iso, lang)}`
    : `${dayWord(iso, today, lang)} at ${clock12(iso, lang)}`;
};

export const ago = (iso: string, nowMs: number, lang: Lang) => {
  const s = Math.max(0, Math.round((nowMs - Date.parse(iso)) / 1000));
  const m = Math.round(s / 60);
  const h = Math.round(m / 60);
  const d = Math.round(h / 24);
  if (lang === "en") {
    if (s < 45) return "just now";
    if (m < 60) return `${m} min ago`;
    if (h < 24) return h === 1 ? "1 hour ago" : `${h} hours ago`;
    return d === 1 ? "yesterday" : `${d} days ago`;
  }
  if (s < 45) return "الحين";
  if (m < 60) return m === 1 ? "قبل دقيقة" : m === 2 ? "قبل دقيقتين" : `قبل ${m} د`;
  if (h < 24) return h === 1 ? "قبل ساعة" : h === 2 ? "قبل ساعتين" : `قبل ${h} س`;
  return d === 1 ? "أمس" : d === 2 ? "قبل يومين" : `قبل ${d} أيام`;
};
