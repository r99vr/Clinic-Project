import { useCallback, useEffect, useRef, useState } from "react";
import {
  AGENT_KEYS,
  api,
  Unauthorized,
  type AgentEvent,
  type AgentKey,
  type AgentsOverview,
  type Chain,
  type ChatMessage,
  type Recovered,
  type Today,
} from "./api";
import { describe } from "./events";

export type Link = "connecting" | "live" | "offline";

const FEED_MAX = 80;
/** Events that land together are shown one by one, so the eye can follow the hand-off. */
const STEP_MS = 800;
/** A longer backlog (after a reconnect) is not worth replaying slowly. */
const REPLAY_MAX = 12;
/** An agent's card stays lit this long after it does something. */
const LIT_MS = 5000;
/** Give up on "typing" if no reply is saved by then (the model failed). */
const REPLY_TIMEOUT_MS = 45_000;

/** Appointment ids an event points at (for the "it just landed" pulse in the schedule). */
function touchedAppointments(e: AgentEvent): number[] {
  const p = e.payload ?? {};
  return [e.appointment_id, p.new_appointment_id, p.new?.appointment_id].filter(
    (x): x is number => typeof x === "number",
  );
}

/** Whose story an event belongs to. Same rule as `_chain_key` in app/dashboard/queries.py. */
const chainKey = (e: AgentEvent): number | null =>
  (e.type === "appointment_rescheduled" ? e.payload?.old?.appointment_id : null) ?? e.appointment_id;

const isAgent = (key: string): key is AgentKey => (AGENT_KEYS as readonly string[]).includes(key);

/** A set whose members leave on their own; adding one again restarts its clock. */
function useFading<K>(ms: number) {
  const [items, setItems] = useState<Set<K>>(new Set());
  const timers = useRef(new Map<K, number>());
  const remove = useCallback((key: K) => {
    window.clearTimeout(timers.current.get(key));
    timers.current.delete(key);
    setItems((s) => {
      if (!s.has(key)) return s;
      const next = new Set(s);
      next.delete(key);
      return next;
    });
  }, []);
  const add = useCallback(
    (...keys: K[]) => {
      if (!keys.length) return;
      setItems((s) => new Set([...s, ...keys]));
      for (const key of keys) {
        window.clearTimeout(timers.current.get(key));
        timers.current.set(key, window.setTimeout(() => remove(key), ms));
      }
    },
    [ms, remove],
  );
  return [items, add, remove] as const;
}

export function useDashboard() {
  const [today, setToday] = useState<Today | null>(null);
  const [recovered, setRecovered] = useState<Recovered | null>(null);
  const [agents, setAgents] = useState<AgentsOverview | null>(null);
  const [chains, setChains] = useState<Chain[]>([]);
  const [chat, setChat] = useState<ChatMessage[]>([]);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [fresh, addFresh] = useFading<number>(2600);
  const [pulse, addPulse] = useFading<number>(4000);
  const [lit, addLit] = useFading<AgentKey>(LIT_MS);
  const [replying, addReplying, removeReplying] = useFading<number>(REPLY_TIMEOUT_MS);
  const [link, setLink] = useState<Link>("connecting");
  const [needsToken, setNeedsToken] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lastId = useRef(0);
  const queue = useRef<AgentEvent[]>([]);
  const stepTimer = useRef<number | undefined>(undefined);
  const refetchTimer = useRef<number | undefined>(undefined);
  const todayRef = useRef<string>("");

  const fail = useCallback((err: unknown) => {
    if (err instanceof Unauthorized) setNeedsToken(true);
    else setError("server");
  }, []);

  const refreshPanels = useCallback(async () => {
    try {
      const [t, r, a, c] = await Promise.all([api.today(), api.recovered(), api.agents(), api.chains()]);
      todayRef.current = t.date;
      setToday(t);
      setRecovered(r);
      setError(null);
      // Events still waiting their turn are already in these; the queue's end refreshes again.
      if (!queue.current.length) {
        setAgents(a);
        setChains(c);
      }
    } catch (err) {
      fail(err);
    }
  }, [fail]);

  const scheduleRefresh = useCallback(() => {
    window.clearTimeout(refetchTimer.current);
    refetchTimer.current = window.setTimeout(refreshPanels, 500);
  }, [refreshPanels]);

  const show = useCallback(
    (e: AgentEvent) => {
      const d = describe(e, todayRef.current, "ar");
      setEvents((list) => [e, ...list].slice(0, FEED_MAX));
      addFresh(e.id);
      if (d.touchesSchedule) addPulse(...touchedAppointments(e));
      if (d.hidden) return;

      const agent = e.agent;
      if (isAgent(agent)) {
        addLit(agent);
        setAgents((o) => o && { ...o, agents: { ...o.agents, [agent]: { ...o.agents[agent], last: e } } });
      }
      const key = chainKey(e);
      if (key !== null) {
        setChains((list) => {
          const old = list.find((c) => c.appointment_id === key);
          if (old?.events.some((x) => x.id === e.id)) return list;
          return [
            { appointment_id: key, events: [...(old?.events ?? []), e] },
            ...list.filter((c) => c !== old),
          ];
        });
      }
    },
    [addFresh, addLit, addPulse],
  );

  const step = useCallback(() => {
    stepTimer.current = undefined;
    while (queue.current.length > REPLAY_MAX) show(queue.current.shift()!);
    const next = queue.current.shift();
    if (!next) return scheduleRefresh();
    show(next);
    stepTimer.current = window.setTimeout(step, STEP_MS);
  }, [scheduleRefresh, show]);

  // First load, then the live stream.
  useEffect(() => {
    if (needsToken) return;
    let source: EventSource | null = null;
    let cancelled = false;

    (async () => {
      let lastChat = 0;
      try {
        const [t, r, a, c, ev, messages] = await Promise.all([
          api.today(), api.recovered(), api.agents(), api.chains(), api.events(), api.chats(),
        ]);
        if (cancelled) return;
        todayRef.current = t.date;
        setToday(t);
        setRecovered(r);
        setAgents(a);
        setChains(c);
        setEvents(ev.slice().reverse());
        setChat(messages);
        lastId.current = ev.length ? ev[ev.length - 1].id : 0;
        lastChat = messages.length ? messages[messages.length - 1].id : 0;
        setError(null);
      } catch (err) {
        fail(err);
        return;
      }

      source = new EventSource(api.streamUrl(lastId.current, lastChat));
      source.onopen = () => setLink("live");
      source.onerror = () => setLink(source?.readyState === EventSource.CLOSED ? "offline" : "connecting");
      source.addEventListener("agent_event", (msg) => {
        const e = JSON.parse((msg as MessageEvent).data) as AgentEvent;
        if (e.id <= lastId.current) return;
        lastId.current = e.id;
        setLink("live");
        queue.current.push(e);
        if (stepTimer.current === undefined) step();
      });
      source.addEventListener("chat_message", (msg) => {
        const m = JSON.parse((msg as MessageEvent).data) as ChatMessage;
        if (m.id <= lastChat) return; // sent again after a reconnect
        lastChat = m.id;
        setChat((list) => [...list, m]);
        if (m.role === "user") addReplying(m.patient_id);
        else {
          removeReplying(m.patient_id);
          addLit("reception");
        }
        scheduleRefresh();
      });
    })();

    return () => {
      cancelled = true;
      source?.close();
      window.clearTimeout(stepTimer.current);
      stepTimer.current = undefined;
      queue.current = [];
    };
  }, [needsToken, fail, step, scheduleRefresh, addLit, addReplying, removeReplying]);

  // Statuses and the "now" line move with the clock.
  useEffect(() => {
    const id = window.setInterval(refreshPanels, 60_000);
    return () => window.clearInterval(id);
  }, [refreshPanels]);

  return {
    today,
    recovered,
    agents,
    chains,
    chat,
    events,
    fresh,
    pulse,
    lit,
    replying,
    link,
    error,
    needsToken,
    refreshPanels,
    tokenAccepted: () => setNeedsToken(false),
  };
}

export function useNow(intervalMs = 5_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}
