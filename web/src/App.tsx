import Feed from "./components/Feed";
import Recovered from "./components/Recovered";
import Schedule from "./components/Schedule";
import SimulateDay from "./components/SimulateDay";
import TokenGate from "./components/TokenGate";
import { longDate } from "./format";
import { useI18n } from "./i18n";
import { useDashboard, useNow } from "./useDashboard";

function Tooth() {
  return (
    <svg viewBox="0 0 32 32" className="size-10" aria-hidden>
      <rect width="32" height="32" rx="9" fill="#12302f" />
      <path
        d="M16 9.2c-1.6-1.3-3.6-1.9-5.4-1.2-2.6 1-3.2 4.2-2.3 7.2.6 2 1 4.1 1.3 6.2.3 1.9.8 3.6 2 3.6s1.5-1.7 1.8-3.4c.3-1.6.9-2.6 2.6-2.6s2.3 1 2.6 2.6c.3 1.7.6 3.4 1.8 3.4s1.7-1.7 2-3.6c.3-2.1.7-4.2 1.3-6.2.9-3 .3-6.2-2.3-7.2-1.8-.7-3.8-.1-5.4 1.2z"
        fill="#f2f5f4"
      />
    </svg>
  );
}

export default function App() {
  const { t, lang, toggle } = useI18n();
  const d = useDashboard();
  const nowMs = useNow();

  if (d.needsToken) return <TokenGate onSaved={d.tokenAccepted} />;

  return (
    <div className="mx-auto flex min-h-dvh max-w-[1600px] flex-col gap-5 p-4 sm:p-6 md:h-dvh">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <Tooth />
        <div className="me-auto">
          <h1 className="text-xl font-semibold leading-tight">{t.clinicName}</h1>
          <p className="text-sm text-ink-soft">{d.today ? longDate(d.today.date, lang) : "\u00a0"}</p>
        </div>
        <button
          type="button"
          onClick={toggle}
          lang={lang === "ar" ? "en" : "ar"}
          aria-label={t.switchToLabel}
          className="rounded-xl border border-line bg-paper px-3.5 py-2.5 text-[15px] font-medium text-ink-soft transition-colors hover:border-ink/30 hover:text-ink"
        >
          {t.switchTo}
        </button>
        <SimulateDay onDone={d.refreshPanels} />
      </header>

      {d.error && (
        <p role="alert" className="rounded-xl bg-rose-soft px-4 py-3 text-sm text-ink">
          {t.serverDown}
        </p>
      )}

      {!d.today || !d.recovered ? (
        !d.error && <p className="py-20 text-center text-muted">{t.loading}</p>
      ) : (
        <div className="grid min-h-0 flex-1 gap-5 md:grid-cols-[minmax(0,1fr)_17.5rem] xl:grid-cols-[minmax(0,1fr)_25rem]">
          <main className="flex min-w-0 flex-col gap-5 md:overflow-y-auto">
            <Recovered data={d.recovered} />
            <Schedule today={d.today} pulse={d.pulse} nowMs={nowMs} onChanged={d.refreshPanels} />
          </main>
          <aside className="flex min-h-[28rem] flex-col md:min-h-0">
            <Feed events={d.events} fresh={d.fresh} today={d.today.date} nowMs={nowMs} link={d.link} />
          </aside>
        </div>
      )}
    </div>
  );
}
