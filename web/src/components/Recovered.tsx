import type { Recovered as R } from "../api";
import { sar } from "../format";

const COLORS: Record<string, string> = {
  waitlist: "#d6456b",
  recall: "#7a4fb5",
  plan_followup: "#4f7d1a",
  payment_reminder: "#2f6fb0",
};

export default function Recovered({ data }: { data: R }) {
  const total = data.total_sar;
  return (
    <section aria-labelledby="recovered-title" className="rounded-2xl bg-ink p-5 text-enamel sm:p-6">
      <h2 id="recovered-title" className="text-sm text-enamel/70">
        المبالغ اللي رجّعها الوكلاء في آخر {data.window_days} يوم
      </h2>
      <p className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-5xl font-semibold tracking-tight sm:text-6xl">{sar(total)}</span>
        <span className="text-lg text-enamel/80">ريال</span>
        <span className="ms-auto text-sm text-enamel/70">
          {data.today_sar > 0 ? (
            <>
              منها <span className="font-semibold text-saffron-soft">{sar(data.today_sar)}</span> ريال اليوم
            </>
          ) : (
            "ما فيه مبالغ مسترجعة اليوم للحين"
          )}
        </span>
      </p>

      {total > 0 && (
        <div className="mt-5 flex h-2.5 overflow-hidden rounded-full bg-enamel/10" aria-hidden>
          {data.items
            .filter((i) => i.amount_sar > 0)
            .map((i) => (
              <span
                key={i.key}
                className="h-full transition-[width] duration-700"
                style={{ width: `${(i.amount_sar / total) * 100}%`, background: COLORS[i.key] ?? "#687d7b" }}
              />
            ))}
        </div>
      )}

      <ul className="mt-4 grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
        {data.items.map((i) => (
          <li key={i.key} className={`flex items-center gap-2.5 text-sm ${i.count ? "" : "opacity-45"}`}>
            <span className="size-2.5 shrink-0 rounded-full" style={{ background: COLORS[i.key] ?? "#687d7b" }} />
            <span className="min-w-0 flex-1 truncate">{i.label}</span>
            <span className="text-enamel/60">{i.count}</span>
            <span className="w-20 text-start font-medium">{sar(i.amount_sar)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
