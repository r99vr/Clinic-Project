import { AGENT_KEYS, type AgentKey, type AgentsOverview, type ChatMessage } from "../api";
import { agentMeta, describe } from "../events";
import { ago } from "../format";
import { useI18n } from "../i18n";
import AgentTooth from "./AgentTooth";
import { Bubble, Typing } from "./Chat";

type State = "working" | "waiting" | "idle" | "off";

interface Props {
  data: AgentsOverview;
  chat: ChatMessage[];
  lit: Set<AgentKey>;
  replying: Set<number>;
  today: string;
  nowMs: number;
  onOpen: (agent: AgentKey) => void;
}

/** The seven agents. A card floods with its agent's color while that agent is working. */
export default function AgentCards(props: Props) {
  const { data, lit, replying } = props;
  const stateOf = (key: AgentKey): State => {
    if (!data.on) return "off";
    if (lit.has(key) || (key === "reception" && replying.size > 0)) return "working";
    if (key === "waitlist" && data.agents.waitlist.numbers.offered) return "waiting";
    return "idle";
  };
  return (
    <ul className="grid gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-[minmax(17rem,1.25fr)_repeat(3,minmax(0,1fr))] lg:grid-rows-2">
      {AGENT_KEYS.map((key) => (
        <Card key={key} {...props} agent={key} state={stateOf(key)} />
      ))}
    </ul>
  );
}

function Card({ agent, state, data, chat, replying, today, nowMs, onOpen }: Props & { agent: AgentKey; state: State }) {
  const { t, lang } = useI18n();
  const meta = agentMeta(agent, lang);
  const { numbers, last } = data.agents[agent];
  const on = state === "working";
  const front = agent === "reception";
  const soft = on ? "text-white/80" : "text-ink-soft";

  return (
    <li
      className={`relative flex min-h-40 flex-col rounded-2xl border p-4 md:max-lg:p-3.5 transition-colors duration-400 has-[button:hover]:border-ink/35 ${
        front ? "sm:col-span-2 md:col-span-3 md:max-lg:grid md:max-lg:grid-cols-[13rem_minmax(0,1fr)] md:max-lg:gap-x-4 lg:col-span-1 lg:row-span-2" : ""
      } ${on ? "text-white" : "border-line bg-paper"}`}
      style={{
        backgroundColor: on ? meta.fill : undefined,
        borderColor: on ? meta.fill : state === "waiting" ? meta.color : undefined,
      }}
      data-state={state}
    >
      <div className="flex items-center gap-3">
        <AgentTooth
          agent={agent}
          fill={on ? "#fff" : `color-mix(in srgb, ${meta.color} 16%, #fff)`}
          glyph={on ? meta.fill : meta.color}
          className="h-12 w-10 shrink-0"
        />
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-[17px] font-semibold leading-tight">
            {/* The button covers the whole card. */}
            <button
              type="button"
              onClick={() => onOpen(agent)}
              aria-label={front ? t.chatsTitle : t.openAgent(meta.name)}
              className="cursor-pointer after:absolute after:inset-0 after:rounded-2xl"
            >
              {meta.name}
            </button>
          </h3>
          <p
            className={`mt-0.5 text-[13px] leading-tight ${on ? "text-white" : state === "waiting" ? "font-medium" : "text-muted"}`}
            style={state === "waiting" ? { color: meta.fill } : undefined}
            aria-live="polite"
          >
            {t.agentState[state]}
          </p>
        </div>
        {last && !front && (
          <time dateTime={last.created_at} className={`shrink-0 self-start pt-1 text-xs md:max-lg:hidden ${on ? "text-white/80" : "text-muted"}`}>
            {ago(last.created_at, nowMs, lang)}
          </time>
        )}
      </div>

      {front ? (
        <LatestChat chat={chat} replying={replying} on={on} />
      ) : (
        <div className="mt-3 flex-1">
          <p className={`line-clamp-2 text-sm leading-relaxed ${on ? "" : "text-ink"}`}>
            {last ? describe(last, today, lang).text : t.agentRole[agent]}
          </p>
        </div>
      )}

      <dl className={`mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[13px] ${soft}`}>
        {Object.entries(numbers)
          .filter(([k, v]) => k in t.agentNumbers && v !== null)
          .map(([k, v]) => (
            <div key={k} className="flex items-baseline gap-1.5">
              <dt>{t.agentNumbers[k]}</dt>
              <dd className={`text-[15px] font-semibold ${on ? "text-white" : "text-ink"}`}>{v}</dd>
            </div>
          ))}
      </dl>
    </li>
  );
}

/** The end of the most recent conversation, so the reception card shows real words. */
function LatestChat({ chat, replying, on }: { chat: ChatMessage[]; replying: Set<number>; on: boolean }) {
  const { t } = useI18n();
  const last = chat[chat.length - 1];
  if (!last) return <p className={`mt-4 flex-1 text-sm md:max-lg:col-start-2 md:max-lg:row-span-2 md:max-lg:row-start-1 md:max-lg:mt-0 leading-relaxed ${on ? "text-white/80" : "text-ink-soft"}`}>{t.chatsEmpty}</p>;
  const lines = chat.filter((m) => m.patient_id === last.patient_id).slice(-6);
  return (
    <div className="mt-3 flex min-h-0 flex-1 flex-col md:max-lg:col-start-2 md:max-lg:row-span-2 md:max-lg:row-start-1 md:max-lg:mt-0">
      <p dir="auto" className={`text-[13px] ${on ? "text-white/80" : "text-muted"}`}>
        {replying.has(last.patient_id) ? t.replyingTo(last.patient) : last.patient}
      </p>
      {/* Reversed so the newest line stays in view and older ones are cut off at the top. */}
      <div className="relative mt-2 min-h-40 flex-1 overflow-hidden md:min-h-24">
        <div className="absolute inset-0 flex flex-col-reverse gap-2 overflow-hidden mask-t-from-80%">
          {replying.has(last.patient_id) && <Typing on={on} />}
          {lines
            .slice()
            .reverse()
            .map((m) => (
              <Bubble key={m.id} m={m} on={on} clamp />
            ))}
        </div>
      </div>
    </div>
  );
}
