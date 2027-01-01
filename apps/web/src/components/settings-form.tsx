"use client";

import { useEffect, useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

/** Her satırda bir numara. Boşluk, nokta ve çizgi atılır. */
export function numbers(text: string): string[] {
  const found = text.split(/[\n,;]/).map((line) => line.replace(/[\s.\-/]/g, "").toUpperCase());
  return [...new Set(found.filter((number) => number !== ""))];
}

export function SettingsForm() {
  const session = useSession();
  const editable = session.role === "owner" || session.role === "admin";
  const [text, setText] = useState<string | null>(null);
  const [days, setDays] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.settings(controller.signal).then(
      (settings) => {
        setFailure(null);
        setText(settings.tax_ids.join("\n"));
        setDays(String(settings.retention_days));
      },
      (error: unknown) => {
        if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
      },
    );
    return () => controller.abort();
  }, [attempt]);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setSaved(false);
    setFailure(null);
    try {
      const settings = await api.saveSettings(
        { tax_ids: numbers(text ?? ""), retention_days: Number(days) },
        session.csrf_token,
      );
      setText(settings.tax_ids.join("\n"));
      setSaved(true);
    } catch (error) {
      if (!handleSignedOut(error)) {
        const invalid = error instanceof ApiFailure && error.status === 422;
        setFailure(invalid ? tr.settings.invalid : failureMessage(error));
      }
    }
    setBusy(false);
  }

  return (
    <div>
      {text === null ? (
        failure !== null && (
          <Notice kind="error" onRetry={() => setAttempt(attempt + 1)}>
            {failure}
          </Notice>
        )
      ) : (
        <form className="settings" onSubmit={save}>
          <label htmlFor="tax-ids">{tr.settings.taxIds}</label>
          <p id="tax-ids-hint">{tr.settings.taxIdsHint}</p>
          <textarea
            id="tax-ids"
            aria-describedby="tax-ids-hint"
            rows={4}
            value={text}
            readOnly={!editable}
            onChange={(event) => {
              setSaved(false);
              setText(event.target.value);
            }}
          />
          <label htmlFor="retention">{tr.settings.retention}</label>
          <p id="retention-hint">{tr.settings.retentionHint}</p>
          <input
            id="retention"
            aria-describedby="retention-hint"
            type="number"
            min={1}
            max={3650}
            required
            value={days}
            readOnly={!editable}
            onChange={(event) => {
              setSaved(false);
              setDays(event.target.value);
            }}
          />
          {failure !== null && <Notice kind="error">{failure}</Notice>}
          {saved && <Notice kind="info">{tr.settings.saved}</Notice>}
          {editable ? (
            <button type="submit" className="primary" disabled={busy}>
              {busy ? tr.settings.saving : tr.settings.save}
            </button>
          ) : (
            <p>{tr.settings.readOnly}</p>
          )}
        </form>
      )}
    </div>
  );
}
