import { useEffect, useState } from "react";
import type { AgentKey } from "./api";
import AgentCards from "./components/AgentCards";
import AgentPanel from "./components/AgentPanel";
import ChainView from "./components/ChainView";
import Feed from "./components/Feed";
import Recovered from "./components/Recovered";
import Schedule from "./components/Schedule";
import SimulateDay from "./components/SimulateDay";
import TokenGate from "./components/TokenGate";
import { longDate, sar } from "./format";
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

type View = "agents" | "schedule";
const VIEWS: View[] = ["agents", "schedule"];

/** The open section lives in the address, so a reload or a second screen keeps it. */
function useView(): View {
  const read = (): View => (location.hash === "#schedule" ? "schedule" : "agents");
  const [view, setView] = useState<View>(read);
  useEffect(() => {
    const update = () => setView(read());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return view;
}

export default function App() {
  const { t, lang, toggle } = useI18n();
  const d = useDashboard();
  const nowMs = useNow();
  const view = useView();
  const [openAgent, setOpenAgent] = useState<AgentKey | null>(null);

  if (d.needsToken) return <TokenGate onSaved={d.tokenAccepted} />;

  return (
    <div className="mx-auto flex min-h-dvh max-w-[1600px] flex-col gap-5 p-4 sm:p-6 md:h-dvh">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <Tooth />
        <div className="me-auto">
          <h1 className="text-xl font-semibold leading-tight">{t.clinicName}</h1>
          <p className="text-sm text-ink-soft">{d.today ? longDate(d.today.date, lang) : "\u00a0"}</p>
        </div>
        <nav aria-label={t.viewsLabel} className="flex rounded-xl bg-line/70 p-1 text-[15px] font-medium">
          {VIEWS.map((v) => (
            <a
              key={v}
              href={`#${v}`}
              aria-current={v === view ? "page" : undefined}
              className="rounded-lg px-4 py-1.5 text-ink-soft transition-colors hover:text-ink aria-[current=page]:bg-paper aria-[current=page]:text-ink"
            >
              {t.views[v]}
            </a>
          ))}
        </nav>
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

      {!d.today || !d.recovered || !d.agents ? (
        !d.error && <p className="py-20 text-center text-muted">{t.loading}</p>
      ) : view === "agents" ? (
        <main className="flex min-h-0 flex-1 flex-col gap-4 md:overflow-y-auto">
          <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 md:max-lg:order-first">
            <h2 className="text-lg font-semibold">{t.teamTitle}</h2>
            <p className="text-[15px] text-ink-soft">
              {t.teamMoney(sar(d.recovered.total_sar), d.recovered.window_days)}
            </p>
          </div>
          <AgentCards
            data={d.agents}
            chat={d.chat}
            lit={d.lit}
            replying={d.replying}
            today={d.today.date}
            nowMs={nowMs}
            onOpen={setOpenAgent}
          />
          <ChainView chains={d.chains} fresh={d.fresh} today={d.today.date} nowMs={nowMs} />
          {openAgent && (
            <AgentPanel
              agent={openAgent}
              chat={d.chat}
              replying={d.replying}
              lastEventId={d.agents.agents[openAgent].last?.id}
              today={d.today.date}
              nowMs={nowMs}
              onClose={() => setOpenAgent(null)}
            />
          )}
        </main>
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
