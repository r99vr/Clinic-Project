import type { AgentEvent } from "../api";
import { agentMeta, describe, type Tone } from "../events";
import { ago } from "../format";
import type { Link } from "../useDashboard";

const TONE_TEXT: Record<Tone, string> = {
  good: "text-ink",
  bad: "text-ink",
  neutral: "text-ink-soft",
  money: "text-ink font-medium",
};

const LINK_TEXT: Record<Link, string> = {
  live: "مباشر",
  connecting: "يتصل…",
  offline: "مفصول",
};

export default function Feed({
  events,
  fresh,
  today,
  nowMs,
  link,
}: {
  events: AgentEvent[];
  fresh: Set<number>;
  today: string;
  nowMs: number;
  link: Link;
}) {
  const rows = events
    .map((e) => ({ e, d: describe(e, today) }))
    .filter(({ d }) => !d.hidden);

  return (
    <section
      aria-labelledby="feed-title"
      className="flex min-h-0 flex-col rounded-2xl border border-line bg-paper"
    >
      <header className="flex items-center justify-between border-b border-line px-5 py-4">
        <h2 id="feed-title" className="text-lg font-semibold">
          نشاط الوكلاء
        </h2>
        <span className="flex items-center gap-2 text-xs text-ink-soft" aria-live="polite">
          <span
            className={`size-2 rounded-full ${link === "live" ? "live-dot bg-rose" : link === "connecting" ? "bg-saffron" : "bg-muted"}`}
          />
          {LINK_TEXT[link]}
        </span>
      </header>

      {rows.length === 0 ? (
        <p className="px-5 py-10 text-center text-sm text-muted">
          أول ما يحجز مريض أو يشتغل وكيل، بيطلع هنا.
        </p>
      ) : (
        <ol className="min-h-0 flex-1 overflow-y-auto" aria-live="polite" aria-relevant="additions">
          {rows.map(({ e, d }) => {
            const agent = agentMeta(e.agent);
            return (
              <li
                key={e.id}
                className={`flex gap-3 border-b border-line/70 px-4 py-3 last:border-0 xl:px-5 ${fresh.has(e.id) ? "landed" : ""}`}
              >
                <span
                  className="mt-1.5 size-2.5 shrink-0 rounded-full"
                  style={{ background: agent.color }}
                  aria-hidden
                />
                <div className="min-w-0 flex-1">
                  <p className={`text-[14px] leading-relaxed ${TONE_TEXT[d.tone]}`}>
                    {d.text}
                  </p>
                  <p className="mt-0.5 flex gap-2 text-xs text-muted">
                    <span style={{ color: agent.color }} className="font-medium">
                      {agent.name}
                    </span>
                    <time dateTime={e.created_at}>{ago(e.created_at, nowMs)}</time>
                  </p>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
