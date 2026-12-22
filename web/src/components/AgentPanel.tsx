import { useEffect, useRef, useState } from "react";
import { api, type AgentEvent, type AgentKey, type ChatMessage } from "../api";
import { agentMeta, describe } from "../events";
import { ago } from "../format";
import { useI18n } from "../i18n";
import AgentTooth from "./AgentTooth";
import Chats from "./Chat";

/** Side panel for one agent: the live chats for reception, the work log for the others. */
export default function AgentPanel({
  agent,
  chat,
  replying,
  lastEventId,
  today,
  nowMs,
  onClose,
}: {
  agent: AgentKey;
  chat: ChatMessage[];
  replying: Set<number>;
  /** Changes when the agent does something new, so the log reloads. */
  lastEventId?: number;
  today: string;
  nowMs: number;
  onClose: () => void;
}) {
  const { t, lang } = useI18n();
  const ref = useRef<HTMLDialogElement>(null);
  const meta = agentMeta(agent, lang);

  useEffect(() => {
    ref.current?.showModal();
  }, []);

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      onClick={(e) => e.target === ref.current && onClose()}
      aria-labelledby="agent-panel-title"
      className="side-panel fixed inset-y-0 end-0 start-auto m-0 h-dvh max-h-none w-[min(28rem,100vw)] max-w-none bg-paper p-0 text-ink backdrop:bg-ink/40"
    >
      <div className="flex h-full flex-col">
        <header className="flex items-start gap-3 p-5" style={{ background: meta.fill, color: "#fff" }}>
          <AgentTooth agent={agent} fill="#fff" glyph={meta.fill} className="h-12 w-10 shrink-0" />
          <div className="min-w-0 flex-1">
            <h2 id="agent-panel-title" className="text-lg font-semibold leading-tight">
              {agent === "reception" ? t.chatsTitle : meta.name}
            </h2>
            <p className="mt-1 text-sm leading-relaxed text-white/85">{t.agentRole[agent]}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="cursor-pointer rounded-xl border border-white/40 px-3 py-1.5 text-sm font-medium hover:bg-white/15"
          >
            {t.close}
          </button>
        </header>
        {agent === "reception" ? (
          <Chats chat={chat} replying={replying} nowMs={nowMs} />
        ) : (
          <Log agent={agent} lastEventId={lastEventId} today={today} nowMs={nowMs} />
        )}
      </div>
    </dialog>
  );
}

function Log({ agent, lastEventId, today, nowMs }: { agent: AgentKey; lastEventId?: number; today: string; nowMs: number }) {
  const { t, lang } = useI18n();
  const [rows, setRows] = useState<AgentEvent[] | "failed" | null>(null);

  useEffect(() => {
    let stale = false;
    api
      .agentEvents(agent)
      .then((list) => !stale && setRows(list.reverse()))
      .catch(() => !stale && setRows("failed"));
    return () => {
      stale = true;
    };
  }, [agent, lastEventId]);

  if (rows === null) return <p className="p-6 text-sm text-muted">{t.loading}</p>;
  if (rows === "failed") return <p role="alert" className="p-6 text-sm text-ink">{t.serverDown}</p>;
  if (!rows.length) return <p className="p-6 text-sm text-ink-soft">{t.agentLogEmpty}</p>;
  return (
    <ol className="min-h-0 flex-1 overflow-y-auto px-5">
      {rows.map((e) => (
        <li key={e.id} className="border-b border-line/70 py-3 last:border-0">
          <p className="text-sm leading-relaxed">{describe(e, today, lang).text}</p>
          <time dateTime={e.created_at} className="text-xs text-muted">
            {ago(e.created_at, nowMs, lang)}
          </time>
        </li>
      ))}
    </ol>
  );
}
