import { useEffect, useRef, useState } from "react";
import { api, type Appointment } from "../api";
import { clock12, sar } from "../format";
import { useI18n } from "../i18n";

/** Details of one appointment, with the one step staff can take next: end the visit, then record a payment at the clinic. */
export default function AppointmentDialog({
  a,
  doctor,
  onClose,
  onChanged,
}: {
  a: Appointment;
  doctor?: string;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { t, lang } = useI18n();
  const ref = useRef<HTMLDialogElement>(null);
  const [state, setState] = useState<"idle" | "saving" | "failed">("idle");
  const step =
    a.status === "booked" || a.status === "confirmed"
      ? { label: t.endVisit, hint: t.endVisitHint, run: () => api.completeVisit(a.id) }
      : a.invoice_status === "pending" || a.invoice_status === "failed"
        ? { label: t.payAtClinic, hint: t.payAtClinicHint, run: () => api.payAtClinic(a.id) }
        : null;

  useEffect(() => {
    ref.current?.showModal();
  }, []);

  // The dialog stays open: after ending the visit, the invoice shows up here a moment later.
  async function save(run: () => Promise<unknown>) {
    setState("saving");
    try {
      await run();
      await onChanged();
      setState("idle");
    } catch {
      setState("failed");
    }
  }

  const rows: [string, string][] = [
    [t.price, `${sar(a.price_sar)} ${t.currency}`],
    ...(a.invoice_status ? [[t.invoice, t.invoiceStatus[a.invoice_status]] as [string, string]] : []),
  ];

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      onClick={(e) => e.target === ref.current && onClose()}
      aria-labelledby="appointment-title"
      className="m-auto w-[min(24rem,calc(100vw-2rem))] rounded-2xl bg-paper p-0 text-ink backdrop:bg-ink/40"
    >
      <div className="p-6">
        <div className="flex items-start justify-between gap-4">
          <h3 id="appointment-title" className="text-lg font-semibold leading-snug">
            <bdi>{a.patient}</bdi>
          </h3>
          <span className="shrink-0 rounded-full bg-enamel px-2.5 py-1 text-xs text-ink-soft">{t.status[a.status]}</span>
        </div>
        <p className="mt-1 text-sm text-ink-soft">
          <bdi>{a.service}</bdi>
          {doctor && (
            <>
              {" · "}
              <bdi>{doctor}</bdi>
            </>
          )}
        </p>
        <p className="mt-0.5 text-sm text-ink-soft">
          {clock12(a.starts_at, lang)} – {clock12(a.ends_at, lang)}
        </p>

        <dl className="mt-4 space-y-2 border-t border-line pt-4 text-sm">
          {rows.map(([label, value]) => (
            <div key={label} className="flex justify-between gap-4">
              <dt className="text-ink-soft">{label}</dt>
              <dd className="font-medium">{value}</dd>
            </div>
          ))}
        </dl>

        {step && <p className="mt-4 text-xs leading-relaxed text-muted">{step.hint}</p>}
        {state === "failed" && (
          <p role="alert" className="mt-3 text-sm text-rose">
            {t.saveFailed}
          </p>
        )}

        <div className="mt-4 flex gap-2">
          {step && (
            <button
              type="button"
              onClick={() => save(step.run)}
              disabled={state === "saving"}
              className="flex-1 rounded-xl bg-ink px-4 py-2.5 text-[15px] font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-wait disabled:opacity-70"
            >
              {state === "saving" ? t.saving : step.label}
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-line px-4 py-2.5 text-[15px] font-medium text-ink-soft hover:border-ink/30 hover:text-ink"
          >
            {t.close}
          </button>
        </div>
      </div>
    </dialog>
  );
}
