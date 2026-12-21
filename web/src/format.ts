const LOCALE = "ar-SA-u-ca-gregory-nu-latn";

export const sar = (n: number) =>
  new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(n);

/** "2026-12-21T17:30+03:00" -> minutes since local midnight (clinic time, as sent). */
export const minutesOfDay = (iso: string) => {
  const [h, m] = iso.slice(11, 16).split(":").map(Number);
  return h * 60 + m;
};

export const hhmm = (iso: string) => iso.slice(11, 16);

/** 17:30 -> "5:30م" */
export const clock12 = (iso: string) => {
  const [h, m] = iso.slice(11, 16).split(":").map(Number);
  const suffix = h < 12 ? "ص" : "م";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${String(m).padStart(2, "0")}${suffix}`;
};

export const hourLabel = (h: number) => {
  const suffix = h < 12 ? "ص" : "م";
  return `${h % 12 === 0 ? 12 : h % 12}${suffix}`;
};

export const longDate = (isoDate: string) =>
  new Intl.DateTimeFormat(LOCALE, {
    weekday: "long",
    day: "numeric",
    month: "long",
    timeZone: "UTC",
  }).format(new Date(`${isoDate.slice(0, 10)}T00:00:00Z`));

/** Day word relative to `today` (YYYY-MM-DD) for an ISO local datetime. */
export const dayWord = (iso: string, today: string) => {
  const d = Date.parse(`${iso.slice(0, 10)}T00:00:00Z`);
  const t = Date.parse(`${today}T00:00:00Z`);
  const diff = Math.round((d - t) / 86_400_000);
  if (diff === 0) return "اليوم";
  if (diff === 1) return "بكرة";
  if (diff === -1) return "أمس";
  if (diff > 1 && diff < 7) return new Intl.DateTimeFormat(LOCALE, { weekday: "long", timeZone: "UTC" }).format(d);
  return new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "long", timeZone: "UTC" }).format(d);
};

export const when = (iso: string | null | undefined, today: string) =>
  iso ? `${dayWord(iso, today)} ${clock12(iso)}` : "";

export const ago = (iso: string, nowMs: number) => {
  const s = Math.max(0, Math.round((nowMs - Date.parse(iso)) / 1000));
  if (s < 45) return "الحين";
  const m = Math.round(s / 60);
  if (m < 60) return m === 1 ? "قبل دقيقة" : m === 2 ? "قبل دقيقتين" : `قبل ${m} د`;
  const h = Math.round(m / 60);
  if (h < 24) return h === 1 ? "قبل ساعة" : h === 2 ? "قبل ساعتين" : `قبل ${h} س`;
  const d = Math.round(h / 24);
  return d === 1 ? "أمس" : `قبل ${d} أيام`;
};
