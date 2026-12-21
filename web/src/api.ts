export type Status = "booked" | "confirmed" | "cancelled" | "completed" | "no_show";

export interface Doctor {
  id: number;
  name: string;
  specialty: string;
  works_today: boolean;
  work_start: string;
  work_end: string;
}

export interface Appointment {
  id: number;
  doctor_id: number;
  patient: string;
  service: string;
  price_sar: number;
  starts_at: string;
  ends_at: string;
  status: Status;
  source: string;
  invoice_status: "pending" | "paid" | "failed" | "cancelled" | null;
}

export interface Today {
  date: string;
  now: string;
  doctors: Doctor[];
  appointments: Appointment[];
  summary: {
    total: number;
    confirmed: number;
    booked: number;
    completed: number;
    cancelled: number;
    no_show: number;
    expected_sar: number;
  };
}

export interface Recovered {
  window_days: number;
  total_sar: number;
  today_sar: number;
  count: number;
  items: { key: string; label: string; count: number; amount_sar: number }[];
}

export interface AgentEvent {
  id: number;
  type: string;
  agent: string;
  patient: string | null;
  appointment_id: number | null;
  service: string | null;
  doctor: string | null;
  starts_at: string | null;
  payload: Record<string, any>;
  created_at: string;
}

export interface SimulateJob {
  name: string;
  label: string;
  status: "ok" | "skipped" | "error";
  reason?: string;
  error?: string;
  result?: Record<string, any> | null;
}

export interface SimulateResult {
  status: "done" | "busy";
  jobs: SimulateJob[];
  seconds?: number;
}

const TOKEN_KEY = "clinic-dashboard-token";

export const token = {
  get: () => localStorage.getItem(TOKEN_KEY) ?? "",
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

export class Unauthorized extends Error {}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/dashboard${path}`, {
    ...init,
    headers: { "X-Dashboard-Token": token.get(), ...(init?.headers ?? {}) },
  });
  if (res.status === 401) throw new Unauthorized();
  if (!res.ok) throw new Error(`${res.status} ${path}`);
  return res.json() as Promise<T>;
}

export const api = {
  today: () => call<Today>("/today"),
  recovered: () => call<Recovered>("/recovered"),
  events: () => call<AgentEvent[]>("/events?limit=60"),
  completeVisit: (id: number) =>
    call<{ id: number; status: Status }>(`/appointments/${id}/complete`, { method: "POST" }),
  payAtClinic: (id: number) =>
    call<{ id: number; invoice_status: string }>(`/appointments/${id}/pay`, { method: "POST" }),
  simulateDay: () => call<SimulateResult>("/simulate-day", { method: "POST" }),
  streamUrl: (after: number) => {
    const q = new URLSearchParams({ after: String(after) });
    const t = token.get();
    if (t) q.set("token", t);
    return `/api/dashboard/stream?${q}`;
  },
};
