import { useEffect, useMemo, useRef, useState } from "react";
import type { ChatMessage } from "../api";
import { ago, clock12 } from "../format";
import { useI18n } from "../i18n";

/** `on`: drawn on the reception agent's lit (dark) card. */
export function Bubble({ m, on = false, clamp = false }: { m: ChatMessage; on?: boolean; clamp?: boolean }) {
  const { lang } = useI18n();
  const patient = m.role === "user";
  const look = patient
    ? on
      ? "bg-white text-ink"
      : "bg-mint-soft text-ink"
    : on
      ? "bg-white/15 text-white"
      : "bg-enamel text-ink";
  return (
    <div className={`flex shrink-0 flex-col ${patient ? "items-start" : "items-end"}`}>
      <p
        dir="auto"
        className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm leading-relaxed [overflow-wrap:anywhere] ${patient ? "rounded-ss-sm" : "rounded-se-sm"} ${look} ${clamp ? "line-clamp-4" : "whitespace-pre-line"}`}
      >
        {m.text}
      </p>
      {!clamp && (
        <time dateTime={m.created_at} className="mt-1 px-1 text-[11px] text-muted">
          {clock12(m.created_at, lang)}
        </time>
      )}
    </div>
  );
}

export function Typing({ on = false }: { on?: boolean }) {
  const { t } = useI18n();
  return (
    <div className="flex shrink-0 justify-end">
      <span
        role="status"
        aria-label={t.typing}
        className={`flex gap-1 rounded-2xl rounded-se-sm px-3.5 py-3 ${on ? "bg-white/15 text-white" : "bg-enamel text-ink"}`}
      >
        {[0, 1, 2].map((i) => (
          <span key={i} className="live-dot size-1.5 rounded-full bg-current" style={{ animationDelay: `${i * 0.2}s` }} />
        ))}
      </span>
    </div>
  );
}

/** Every recent conversation, updating as the messages land. */
export default function Chats({ chat, replying, nowMs }: { chat: ChatMessage[]; replying: Set<number>; nowMs: number }) {
  const { t, lang } = useI18n();
  const [picked, setPicked] = useState<number | null>(null);
  const end = useRef<HTMLDivElement>(null);

  const people = useMemo(() => {
    const latest = new Map<number, ChatMessage>();
    for (const m of chat) latest.set(m.patient_id, m);
    return [...latest.values()].sort((a, b) => b.id - a.id);
  }, [chat]);
  const openId = picked ?? people[0]?.patient_id;
  const lines = chat.filter((m) => m.patient_id === openId);
  const typing = openId !== undefined && replying.has(openId);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [openId, lines.length, typing]);

  if (!people.length) return <p className="p-6 text-sm leading-relaxed text-ink-soft">{t.chatsEmpty}</p>;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <ul className="flex shrink-0 gap-2 overflow-x-auto border-b border-line px-5 py-3">
        {people.map((p) => (
          <li key={p.patient_id} className="shrink-0">
            <button
              type="button"
              onClick={() => setPicked(p.patient_id)}
              aria-pressed={p.patient_id === openId}
              className="cursor-pointer rounded-xl px-3 py-1.5 text-start text-sm transition-colors hover:bg-enamel aria-pressed:bg-ink aria-pressed:text-white"
            >
              <span dir="auto" className="block max-w-36 truncate font-medium">
                {p.patient}
              </span>
              <span className="block text-xs opacity-70">
                {replying.has(p.patient_id) ? t.typing : ago(p.created_at, nowMs, lang)}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-5" aria-live="polite">
        {lines.map((m) => (
          <Bubble key={m.id} m={m} />
        ))}
        {typing && <Typing />}
        <div ref={end} />
      </div>
    </div>
  );
}
