import { useCallback, useEffect, useRef, useState } from "react";
import { api, Unauthorized, type AgentEvent, type Recovered, type Today } from "./api";
import { describe } from "./events";

export type Link = "connecting" | "live" | "offline";

const FEED_MAX = 80;

/** Appointment ids an event points at (for the "it just landed" pulse in the schedule). */
function touchedAppointments(e: AgentEvent): number[] {
  const p = e.payload ?? {};
  return [e.appointment_id, p.new_appointment_id, p.new?.appointment_id].filter(
    (x): x is number => typeof x === "number",
  );
}

export function useDashboard() {
  const [today, setToday] = useState<Today | null>(null);
  const [recovered, setRecovered] = useState<Recovered | null>(null);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  const [pulse, setPulse] = useState<Set<number>>(new Set());
  const [link, setLink] = useState<Link>("connecting");
  const [needsToken, setNeedsToken] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lastId = useRef(0);
  const refetchTimer = useRef<number | undefined>(undefined);
  const todayRef = useRef<string>("");

  const fail = useCallback((err: unknown) => {
    if (err instanceof Unauthorized) setNeedsToken(true);
    else setError("ما قدرنا نوصل للخادم. تأكد إن الـAPI شغّال.");
  }, []);

  const refreshPanels = useCallback(async () => {
    try {
      const [t, r] = await Promise.all([api.today(), api.recovered()]);
      todayRef.current = t.date;
      setToday(t);
      setRecovered(r);
      setError(null);
    } catch (err) {
      fail(err);
    }
  }, [fail]);

  const scheduleRefresh = useCallback(() => {
    window.clearTimeout(refetchTimer.current);
    refetchTimer.current = window.setTimeout(refreshPanels, 500);
  }, [refreshPanels]);

  const flash = useCallback((setter: typeof setFresh, ids: number[], ms: number) => {
    if (!ids.length) return;
    setter((s) => new Set([...s, ...ids]));
    window.setTimeout(() => {
      setter((s) => {
        const next = new Set(s);
        ids.forEach((id) => next.delete(id));
        return next;
      });
    }, ms);
  }, []);

  // First load, then the live stream.
  useEffect(() => {
    if (needsToken) return;
    let source: EventSource | null = null;
    let cancelled = false;

    (async () => {
      try {
        const [t, r, ev] = await Promise.all([api.today(), api.recovered(), api.events()]);
        if (cancelled) return;
        todayRef.current = t.date;
        setToday(t);
        setRecovered(r);
        setEvents(ev.slice().reverse());
        lastId.current = ev.length ? ev[ev.length - 1].id : 0;
        setError(null);
      } catch (err) {
        fail(err);
        return;
      }

      source = new EventSource(api.streamUrl(lastId.current));
      source.onopen = () => setLink("live");
      source.onerror = () => setLink(source?.readyState === EventSource.CLOSED ? "offline" : "connecting");
      source.addEventListener("agent_event", (msg) => {
        const e = JSON.parse((msg as MessageEvent).data) as AgentEvent;
        if (e.id <= lastId.current) return;
        lastId.current = e.id;
        setLink("live");
        setEvents((list) => [e, ...list].slice(0, FEED_MAX));
        flash(setFresh, [e.id], 2600);
        const d = describe(e, todayRef.current);
        if (d.touchesSchedule) {
          flash(setPulse, touchedAppointments(e), 4000);
          scheduleRefresh();
        }
      });
    })();

    return () => {
      cancelled = true;
      source?.close();
    };
  }, [needsToken, fail, flash, scheduleRefresh]);

  // Statuses and the "now" line move with the clock.
  useEffect(() => {
    const id = window.setInterval(refreshPanels, 60_000);
    return () => window.clearInterval(id);
  }, [refreshPanels]);

  return {
    today,
    recovered,
    events,
    fresh,
    pulse,
    link,
    error,
    needsToken,
    refreshPanels,
    tokenAccepted: () => setNeedsToken(false),
  };
}

export function useNow(intervalMs = 20_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}
