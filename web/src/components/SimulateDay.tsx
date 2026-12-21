import { useEffect, useState } from "react";
import { api, Unauthorized, type SimulateJob, type SimulateResult } from "../api";

function jobLine(j: SimulateJob): string {
  if (j.status === "skipped") return j.reason === "no_bot" ? "متوقف: البوت مو شغّال" : "تخطّى";
  if (j.status === "error") return "صار خطأ، شوف سجل الخادم";
  const r = j.result ?? {};
  if (typeof r.sent === "number") {
    const parts = [`أرسل ${r.sent}`];
    if (r.failed) parts.push(`فشل ${r.failed}`);
    return parts.join("، ");
  }
  return "اشتغل";
}

export default function SimulateDay({ onDone }: { onDone: () => void }) {
  const [state, setState] = useState<"idle" | "running">("idle");
  const [result, setResult] = useState<SimulateResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!result && !error) return;
    const id = window.setTimeout(() => {
      setResult(null);
      setError(null);
    }, 9000);
    return () => window.clearTimeout(id);
  }, [result, error]);

  async function run() {
    setState("running");
    setError(null);
    setResult(null);
    try {
      const r = await api.simulateDay();
      setResult(r);
      onDone();
    } catch (err) {
      setError(err instanceof Unauthorized ? "الرمز غلط، حدّث الصفحة" : "ما اشتغلت المحاكاة، جرّب مرة ثانية");
    } finally {
      setState("idle");
    }
  }

  return (
    <div className="relative">
      <button
        type="button"
        onClick={run}
        disabled={state === "running"}
        className="flex items-center gap-2 rounded-xl bg-rose px-4 py-2.5 text-[15px] font-medium text-white transition-colors hover:bg-[#c23a5f] disabled:cursor-wait disabled:opacity-80"
      >
        <svg viewBox="0 0 20 20" className={`size-4 ${state === "running" ? "animate-spin" : ""}`} aria-hidden>
          {state === "running" ? (
            <path d="M10 2a8 8 0 1 0 8 8h-2a6 6 0 1 1-6-6z" fill="currentColor" />
          ) : (
            <path d="M14.5 10 6 15V5z" fill="currentColor" transform="matrix(-1 0 0 1 20 0)" />
          )}
        </svg>
        {state === "running" ? "الوكلاء يشتغلون…" : "محاكاة يوم"}
      </button>

      {(result || error) && (
        <div
          role="status"
          className="absolute end-0 top-full z-10 mt-2 w-72 rounded-xl border border-line bg-paper p-4 text-sm shadow-[0_12px_32px_-12px_rgb(18_48_47/0.35)]"
        >
          {error ? (
            <p className="text-rose">{error}</p>
          ) : result?.status === "busy" ? (
            <p>فيه محاكاة شغّالة الحين، انتظر ثواني.</p>
          ) : (
            <>
              <p className="font-medium">
                خلصت المحاكاة{result?.seconds !== undefined ? ` في ${result.seconds} ثانية` : ""}
              </p>
              <ul className="mt-2 space-y-1.5">
                {result?.jobs.map((j) => (
                  <li key={j.name} className="flex justify-between gap-3">
                    <span>{j.label}</span>
                    <span className={j.status === "ok" ? "text-mint" : "text-muted"}>{jobLine(j)}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}
