import { useState } from "react";
import type { Appointment, Doctor, Status, Today } from "../api";
import { clock12, hourLabel, minutesOfDay } from "../format";
import { useI18n } from "../i18n";
import AppointmentDialog from "./AppointmentDialog";

const STATUS: Record<Status, string> = {
  booked: "bg-paper border border-ink/25 text-ink",
  confirmed: "bg-mint-soft border border-mint/50 text-ink",
  completed: "bg-line/60 border border-transparent text-ink-soft",
  cancelled: "cancelled-hatch border border-dashed border-muted/50 text-muted line-through decoration-muted/40",
  no_show: "bg-rose-soft/60 border border-rose/40 text-ink-soft",
};

const LEGEND: Status[] = ["booked", "confirmed", "completed", "no_show", "cancelled"];

function clinicMinutesNow(nowMs: number, sampleIso: string) {
  const m = sampleIso.match(/([+-])(\d{2}):(\d{2})$/);
  const offset = m ? (m[1] === "-" ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : 180;
  return (((Math.floor(nowMs / 60_000) + offset) % 1440) + 1440) % 1440;
}

function spanOf(doctors: Doctor[]) {
  const working = doctors.filter((d) => d.works_today);
  const list = working.length ? working : doctors;
  const toMin = (t: string) => Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5));
  const start = Math.min(...list.map((d) => toMin(d.work_start)));
  const end = Math.max(...list.map((d) => toMin(d.work_end)));
  return { start: Math.floor(start / 60) * 60, end: Math.ceil(end / 60) * 60 };
}

function Block({
  a,
  start,
  span,
  pulse,
  onOpen,
}: {
  a: Appointment;
  start: number;
  span: number;
  pulse: boolean;
  onOpen: () => void;
}) {
  const { t, lang } = useI18n();
  const s = minutesOfDay(a.starts_at);
  const e = minutesOfDay(a.ends_at);
  const right = ((s - start) / span) * 100;
  const width = (Math.max(e - s, 15) / span) * 100;
  const fromAgent = a.source === "waitlist" ? t.fromWaitlist : a.source === "recall" ? t.fromRecall : a.source === "plan_followup" ? t.fromPlan : null;
  return (
    <button
      type="button"
      onClick={onOpen}
      className={`@container absolute inset-y-1.5 cursor-pointer overflow-hidden rounded-lg px-1.5 py-1.5 text-start ${STATUS[a.status]} ${pulse ? "ring-pulse" : ""}`}
      style={{ insetInlineStart: `calc(${right}% + 1px)`, width: `calc(${width}% - 2px)` }}
      title={`${a.patient}\n${a.service}\n${clock12(a.starts_at, lang)} – ${clock12(a.ends_at, lang)}\n${t.status[a.status]}${fromAgent ? ` (${fromAgent})` : ""}`}
    >
      <div dir="auto" className="truncate text-[13px] font-medium leading-tight">
        <span className="@[6.5rem]:hidden">{a.patient.split(" ")[0]}</span>
        <span className="hidden @[6.5rem]:inline">{a.patient}</span>
      </div>
      <div dir="auto" className="mt-0.5 truncate text-[11px] leading-tight opacity-75">{a.service}</div>
      {fromAgent && (
        <span
          aria-label={fromAgent}
          className="absolute end-1.5 top-1.5 size-1.5 rounded-full bg-rose"
        />
      )}
    </button>
  );
}

export default function Schedule({
  today,
  pulse,
  nowMs,
  onChanged,
}: {
  today: Today;
  pulse: Set<number>;
  nowMs: number;
  onChanged: () => Promise<void>;
}) {
  const { t, lang, dir } = useI18n();
  const [openId, setOpenId] = useState<number | null>(null);
  const open = today.appointments.find((a) => a.id === openId);
  const center = `translateX(${dir === "rtl" ? 50 : -50}%)`;
  const { start, end } = spanOf(today.doctors);
  const span = end - start;
  const hours = Array.from({ length: span / 60 + 1 }, (_, i) => start / 60 + i);
  const nowMin = clinicMinutesNow(nowMs, today.now);
  const nowPct = nowMin >= start && nowMin <= end ? ((nowMin - start) / span) * 100 : null;
  const s = today.summary;

  return (
    <section aria-labelledby="schedule-title" className="flex-1 rounded-2xl bg-paper p-5 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <h2 id="schedule-title" className="text-xl font-semibold">
          {t.scheduleTitle}
        </h2>
        <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-ink-soft">
          <div className="flex gap-1.5">
            <dt>{t.statAppointments}</dt>
            <dd className="font-semibold text-ink">{s.total}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt>{t.statConfirmed}</dt>
            <dd className="font-semibold text-mint">{s.confirmed}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt>{t.statBooked}</dt>
            <dd className="font-semibold text-ink">{s.booked}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt>{t.statCancelled}</dt>
            <dd className="font-semibold text-muted">{s.cancelled}</dd>
          </div>
        </dl>
      </div>

      <div className="-mx-5 mt-5 overflow-x-auto px-5 sm:mx-0 sm:px-0">
      <div className="grid min-w-[36rem] grid-cols-[6.5rem_1fr] gap-x-3 xl:grid-cols-[9.5rem_1fr]">
        {/* hour axis */}
        <div />
        <div className="relative h-6 text-[11px] text-muted">
          {hours.map((h, i) => (
            <span
              key={h}
              className="absolute top-0 whitespace-nowrap"
              style={
                i === hours.length - 1
                  ? { insetInlineEnd: 0 }
                  : { insetInlineStart: `${(i * 60 * 100) / span}%`, transform: i === 0 ? undefined : center }
              }
            >
              {hourLabel(h, lang)}
            </span>
          ))}
        </div>

        {today.doctors.map((d) => {
          const appts = today.appointments.filter((a) => a.doctor_id === d.id);
          return (
            <div key={d.id} className="contents">
              <div className="flex flex-col justify-center border-t border-line py-3 pe-2">
                <div className="text-[15px] font-medium leading-snug">
                  <bdi>{d.name}</bdi>
                </div>
                <div className="hidden truncate text-xs text-muted xl:block">
                  <bdi>{d.specialty}</bdi>
                </div>
              </div>
              <div className="relative h-[clamp(4.5rem,10vh,7rem)] border-t border-line">
                {hours.map((h, i) => (
                  <span
                    key={h}
                    aria-hidden
                    className="absolute inset-y-0 w-px bg-line/70"
                    style={{ insetInlineStart: `${(i * 60 * 100) / span}%` }}
                  />
                ))}
                {d.works_today ? (
                  appts.map((a) => (
                    <Block
                      key={a.id}
                      a={a}
                      start={start}
                      span={span}
                      pulse={pulse.has(a.id)}
                      onOpen={() => setOpenId(a.id)}
                    />
                  ))
                ) : (
                  <div className="absolute inset-1.5 flex items-center rounded-lg bg-enamel px-3 text-sm text-muted">
                    {t.offToday}
                  </div>
                )}
                {d.works_today && appts.length === 0 && (
                  <div className="absolute inset-0 flex items-center px-3 text-sm text-muted">
                    {t.noAppointments}
                  </div>
                )}
                {nowPct !== null && (
                  <span
                    aria-hidden
                    className="pointer-events-none absolute -inset-y-px w-0.5 rounded bg-rose"
                    style={{ insetInlineStart: `${nowPct}%` }}
                  />
                )}
              </div>
            </div>
          );
        })}

        {/* now label under the lanes */}
        <div />
        <div className="relative h-6 border-t border-line">
          {nowPct !== null && (
            <span
              className="absolute top-1 rounded-full bg-rose px-2 py-0.5 text-[11px] font-medium text-white"
              style={{ insetInlineStart: `${nowPct}%`, transform: center }}
            >
              {t.now}
            </span>
          )}
        </div>
      </div>

      </div>

      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-xs text-ink-soft">
        {LEGEND.map((k) => (
          <li key={k} className="flex items-center gap-1.5">
            <span className={`inline-block h-3 w-5 rounded ${STATUS[k]}`} />
            {t.status[k]}
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <span className="inline-block size-1.5 rounded-full bg-rose" />
          {t.byAgent}
        </li>
      </ul>

      {open && (
        <AppointmentDialog
          a={open}
          doctor={today.doctors.find((d) => d.id === open.doctor_id)?.name}
          onClose={() => setOpenId(null)}
          onChanged={onChanged}
        />
      )}
    </section>
  );
}
