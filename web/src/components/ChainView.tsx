import { useEffect, useState } from "react";
import type { AgentEvent, Chain } from "../api";
import { agentMeta, describe } from "../events";
import { ago, sar, when } from "../format";
import { useI18n, type Strings } from "../i18n";
import AgentTooth from "./AgentTooth";

const MAX_STEPS = 6;
/** Side by side with the phone the page is half as wide, so older steps are left out there. */
const MAX_STEPS_NARROW = 4;
/** How long to say an agent is about to pick something up, before assuming it won't. */
const HANDOFF_MS = 20_000;

/** What the chain is waiting for, if anything. */
function nextStep(last: AgentEvent, nowMs: number): { agent: string; key: keyof Strings["chainNext"] } | null {
  const justNow = nowMs - Date.parse(last.created_at) < HANDOFF_MS;
  switch (last.type) {
    case "appointment_cancelled":
    case "appointment_rescheduled":
      return justNow ? { agent: "waitlist", key: "search" } : null;
    case "waitlist_offer_sent":
      return Date.parse(last.payload.expires_at) > nowMs ? { agent: "waitlist", key: "offer" } : null;
    case "visit_completed":
      return justNow ? { agent: "payment", key: "invoice" } : null;
    case "invoice_sent":
    case "payment_reminder_sent":
      return { agent: "payment", key: "payment" };
    case "reminder_sent":
      return last.starts_at && Date.parse(last.starts_at) > nowMs ? { agent: "reminder", key: "confirm" } : null;
    case "review_requested":
      return last.payload.sent === false ? null : { agent: "reviews", key: "review" };
    default:
      return null;
  }
}

/** The appointment a chain is about, read from its first event that isn't the waitlist's. */
function subject(chain: Chain, today: string, lang: "ar" | "en") {
  const e = chain.events.find((x) => x.agent !== "waitlist" && x.patient) ?? chain.events[0];
  const slot = e.type === "appointment_rescheduled" ? e.payload.old : null;
  const at = when(slot?.starts_at ?? e.starts_at, today, lang);
  return { who: e.patient ?? "", what: `${e.service ?? ""} ${at}`.trim() };
}

/**
 * One appointment's story, passed from agent to agent. Drawn like braces: each step is the
 * agent's tooth, and one wire runs through them all.
 */
export default function ChainView({
  chains,
  fresh,
  today,
  nowMs,
}: {
  chains: Chain[];
  fresh: Set<number>;
  today: string;
  nowMs: number;
}) {
  const { t, lang } = useI18n();
  const [picked, setPicked] = useState<number | null>(null);

  // Something new happened: follow it, whatever was picked before.
  const newest = chains[0]?.events.at(-1)?.id;
  const newestIsLive = newest !== undefined && fresh.has(newest);
  useEffect(() => {
    if (newestIsLive) setPicked(null);
  }, [newest, newestIsLive]);

  const [following, setFollowing] = useState<number | null>(null);
  useEffect(() => {
    if (newestIsLive) setFollowing(chains[0].appointment_id);
  }, [newest, newestIsLive, chains]);

  const byId = (id: number | null) => chains.find((c) => c.appointment_id === id);
  const chain = byId(picked) ?? byId(following) ?? chains.find((c) => c.events.length > 1) ?? chains[0];

  if (!chain)
    return (
      <section aria-labelledby="chain-title" className="rounded-2xl bg-paper p-5">
        <h2 id="chain-title" className="text-lg font-semibold">{t.chainTitle}</h2>
        <p className="mt-2 text-sm text-ink-soft">{t.chainEmpty}</p>
      </section>
    );

  const about = subject(chain, today, lang);
  const steps = chain.events.slice(-MAX_STEPS);
  const earlier = chain.events.length - steps.length;
  const next = nextStep(chain.events[chain.events.length - 1], nowMs);
  const others = chains.filter((c) => c !== chain).slice(0, 3);

  return (
    <section aria-labelledby="chain-title" className="flex-1 rounded-2xl bg-paper p-5 md:max-lg:order-first md:max-lg:flex-none">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 id="chain-title" className="text-lg font-semibold">{t.chainTitle}</h2>
        <p className="text-sm text-ink-soft">
          {t.chainAbout(`\u2068${about.who}\u2069`, `\u2068${about.what}\u2069`)}
        </p>
        {earlier > 0 && <p className="text-xs text-muted">{t.chainEarlier(earlier)}</p>}
        {others.length > 0 && (
          <div className="ms-auto flex flex-wrap items-center gap-2 text-sm">
            <span className="text-muted">{t.chainOthers}</span>
            {others.map((c) => (
              <button
                key={c.appointment_id}
                type="button"
                onClick={() => setPicked(c.appointment_id)}
                className="flex cursor-pointer items-center gap-2 rounded-xl bg-enamel px-3 py-1 transition-colors hover:bg-line"
              >
                <bdi>{subject(c, today, lang).who}</bdi>
                <span className="flex gap-1" aria-hidden>
                  {[...new Set(c.events.map((e) => e.agent))].map((a) => (
                    <span key={a} className="size-2 rounded-full" style={{ background: agentMeta(a, lang).color }} />
                  ))}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>

      <ol key={chain.appointment_id} className="mt-5 flex flex-col overflow-x-clip md:flex-row">
        {steps.map((e, i) => {
          const d = describe(e, today, lang);
          return (
            <Step
              key={e.id}
              agent={e.agent}
              first={i === 0}
              wideOnly={i < steps.length - MAX_STEPS_NARROW}
              firstNarrow={i === steps.length - MAX_STEPS_NARROW}
              landed={fresh.has(e.id)}
              time={ago(e.created_at, nowMs, lang)}
              text={d.text}
              gain={e.refilled_sar ? t.chainRefilled(sar(e.refilled_sar)) : undefined}
            />
          );
        })}
        {next && <Step agent={next.agent} first={false} pending text={t.chainNext[next.key]} />}
      </ol>
    </section>
  );
}

function Step({
  agent,
  first,
  wideOnly = false,
  firstNarrow = false,
  landed = false,
  pending = false,
  time,
  text,
  gain,
}: {
  agent: string;
  first: boolean;
  wideOnly?: boolean;
  firstNarrow?: boolean;
  landed?: boolean;
  pending?: boolean;
  time?: string;
  text: string;
  gain?: string;
}) {
  const { lang } = useI18n();
  const meta = agentMeta(agent, lang);
  return (
    <li className={`relative flex min-w-0 gap-4 pb-5 last:pb-0 md:max-w-60 md:flex-1 md:flex-col md:gap-3 md:pb-0 ${wideOnly ? "md:max-lg:hidden" : ""}`}>
      {/* The wire from the previous tooth to this one. */}
      {!first && (
        <span
          aria-hidden
          className={`wire absolute ${firstNarrow ? "md:max-lg:hidden" : ""} ${landed ? "wire-draw" : ""} ${pending ? "wire-pending" : ""}`}
          style={{ color: meta.color }}
        />
      )}
      <AgentTooth
        agent={agent}
        fill={pending ? "#fff" : meta.fill}
        glyph={pending ? meta.color : "#fff"}
        dashed={pending}
        className={`relative h-14 w-12 shrink-0 ${landed ? "tooth-land" : ""}`}
      />
      <div className="min-w-0 md:pe-4">
        <p className="flex flex-wrap items-baseline gap-x-2 text-[13px] font-medium" style={{ color: meta.fill }}>
          {meta.name}
          {time && <span className="text-xs font-normal text-muted">{time}</span>}
        </p>
        <p className={`mt-0.5 text-sm leading-relaxed ${pending ? "text-ink-soft" : ""}`}>{text}</p>
        {gain && <p className="mt-1.5 inline-block rounded-lg bg-mint-soft px-2 py-1 text-sm font-semibold">{gain}</p>}
      </div>
    </li>
  );
}
