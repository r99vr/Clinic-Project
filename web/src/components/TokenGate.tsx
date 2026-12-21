import { useState, type FormEvent } from "react";
import { token } from "../api";
import { useI18n } from "../i18n";

export default function TokenGate({ onSaved }: { onSaved: () => void }) {
  const { t } = useI18n();
  const [value, setValue] = useState("");
  const hadToken = Boolean(token.get());

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!value.trim()) return;
    token.set(value.trim());
    onSaved();
  }

  return (
    <main className="grid min-h-dvh place-items-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm rounded-2xl bg-paper p-7">
        <h1 className="text-xl font-semibold">{t.pageTitle}</h1>
        <p className="mt-2 text-sm text-ink-soft">
          {hadToken ? t.tokenWrong : t.tokenAsk}
        </p>
        <label className="mt-5 block text-sm font-medium" htmlFor="token">
          {t.tokenLabel}
        </label>
        <input
          id="token"
          type="password"
          autoFocus
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="mt-1.5 w-full rounded-lg border border-line bg-enamel px-3 py-2.5 outline-none focus:border-ink"
          dir="ltr"
        />
        <button type="submit" className="mt-5 w-full rounded-lg bg-ink py-2.5 font-medium text-enamel hover:bg-ink-soft">
          {t.tokenOpen}
        </button>
      </form>
    </main>
  );
}
