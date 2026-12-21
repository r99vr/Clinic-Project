import type { Appointment, Doctor, Status, Today } from "../api";
import { clock12, hourLabel, minutesOfDay } from "../format";

const STATUS: Record<Status, { label: string; block: string }> = {
  booked: { label: "محجوز", block: "bg-paper border border-ink/25 text-ink" },
  confirmed: { label: "مأكّد", block: "bg-mint-soft border border-mint/50 text-ink" },
  completed: { label: "انتهى", block: "bg-line/60 border border-transparent text-ink-soft" },
  cancelled: {
    label: "ملغي",
    block: "cancelled-hatch border border-dashed border-muted/50 text-muted line-through decoration-muted/40",
  },
  no_show: { label: "ما حضر", block: "bg-rose-soft/60 border border-rose/40 text-ink-soft" },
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
}: {
  a: Appointment;
  start: number;
  span: number;
  pulse: boolean;
}) {
  const s = minutesOfDay(a.starts_at);
  const e = minutesOfDay(a.ends_at);
  const right = ((s - start) / span) * 100;
  const width = (Math.max(e - s, 15) / span) * 100;
  const st = STATUS[a.status];
  const fromAgent =
    a.source === "waitlist" ? "من قائمة الانتظار" : a.source === "recall" ? "من الاستدعاء" : null;
  return (
    <div
      className={`@container absolute inset-y-1.5 overflow-hidden rounded-lg px-1.5 py-1.5 ${st.block} ${pulse ? "ring-pulse" : ""}`}
      style={{ right: `calc(${right}% + 1px)`, width: `calc(${width}% - 2px)` }}
      title={`${a.patient}\n${a.service}\n${clock12(a.starts_at)} – ${clock12(a.ends_at)}\n${st.label}${fromAgent ? `، ${fromAgent}` : ""}`}
    >
      <div className="truncate text-[13px] font-medium leading-tight">
        <span className="@[6.5rem]:hidden">{a.patient.split(" ")[0]}</span>
        <span className="hidden @[6.5rem]:inline">{a.patient}</span>
      </div>
      <div className="mt-0.5 truncate text-[11px] leading-tight opacity-75">{a.service}</div>
      {fromAgent && (
        <span
          aria-label={fromAgent}
          className="absolute top-1.5 left-1.5 size-1.5 rounded-full bg-rose"
        />
      )}
    </div>
  );
}

export default function Schedule({
  today,
  pulse,
  nowMs,
}: {
  today: Today;
  pulse: Set<number>;
  nowMs: number;
}) {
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
          مواعيد اليوم
        </h2>
        <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-ink-soft">
          <div className="flex gap-1.5">
            <dt>المواعيد</dt>
            <dd className="font-semibold text-ink">{s.total}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt>مأكّدة</dt>
            <dd className="font-semibold text-mint">{s.confirmed}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt>تنتظر التأكيد</dt>
            <dd className="font-semibold text-ink">{s.booked}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt>ملغاة</dt>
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
              style={{ right: `${(i * 60 * 100) / span}%`, transform: "translateX(50%)" }}
            >
              {hourLabel(h)}
            </span>
          ))}
        </div>

        {today.doctors.map((d) => {
          const appts = today.appointments.filter((a) => a.doctor_id === d.id);
          return (
            <div key={d.id} className="contents">
              <div className="flex flex-col justify-center border-t border-line py-3 pe-2">
                <div className="text-[15px] font-medium leading-snug">{d.name}</div>
                <div className="hidden truncate text-xs text-muted xl:block">{d.specialty}</div>
              </div>
              <div className="relative h-[clamp(4.5rem,10vh,7rem)] border-t border-line">
                {hours.map((h, i) => (
                  <span
                    key={h}
                    aria-hidden
                    className="absolute inset-y-0 w-px bg-line/70"
                    style={{ right: `${(i * 60 * 100) / span}%` }}
                  />
                ))}
                {d.works_today ? (
                  appts.map((a) => (
                    <Block key={a.id} a={a} start={start} span={span} pulse={pulse.has(a.id)} />
                  ))
                ) : (
                  <div className="absolute inset-1.5 flex items-center rounded-lg bg-enamel px-3 text-sm text-muted">
                    ما عندها دوام اليوم
                  </div>
                )}
                {d.works_today && appts.length === 0 && (
                  <div className="absolute inset-0 flex items-center px-3 text-sm text-muted">
                    ما فيه مواعيد محجوزة
                  </div>
                )}
                {nowPct !== null && (
                  <span
                    aria-hidden
                    className="pointer-events-none absolute -inset-y-px w-0.5 rounded bg-rose"
                    style={{ right: `${nowPct}%` }}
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
              style={{ right: `${nowPct}%`, transform: "translateX(50%)" }}
            >
              الحين
            </span>
          )}
        </div>
      </div>

      </div>

      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-xs text-ink-soft">
        {LEGEND.map((k) => (
          <li key={k} className="flex items-center gap-1.5">
            <span className={`inline-block h-3 w-5 rounded ${STATUS[k].block}`} />
            {STATUS[k].label}
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <span className="inline-block size-1.5 rounded-full bg-rose" />
          جابه وكيل
        </li>
      </ul>
    </section>
  );
}
