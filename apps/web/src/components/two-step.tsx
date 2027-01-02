"use client";

import { useEffect, useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { TotpSetup, TotpStatus } from "@/lib/contract";
import { timestamp } from "@/lib/format";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { explainPassword } from "./password-failure";
import { PasswordInput } from "./password-input";
import { QrCode } from "./qr-code";
import { handleSignedOut, useReplaceSession, useSession } from "./session";

const FEW_CODES = 3;

function explain(error: unknown): string {
  return error instanceof ApiFailure && error.code === "TOTP_INVALID"
    ? tr.login.wrongCode
    : explainPassword(error);
}

/** Kapalıysa kurulum, açıksa kapatma; kurtarma kodları yalnızca açılınca bir kez görünür. */
export function TwoStep() {
  const session = useSession();
  const replaceSession = useReplaceSession();
  const [status, setStatus] = useState<TotpStatus | null>(null);
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [closing, setClosing] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    api.totp(signal).then(setStatus, (error: unknown) => {
      if (!signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
    });
    return () => controller.abort();
  }, [attempt]);

  function submit(action: (values: FormData) => Promise<void>) {
    return async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      const values = new FormData(event.currentTarget);
      setBusy(true);
      setFailure(null);
      setMessage(null);
      try {
        await action(values);
      } catch (error) {
        if (!handleSignedOut(error)) setFailure(explain(error));
      }
      setBusy(false);
    };
  }

  const start = submit(async (values) => {
    setSetup(await api.startTotp(String(values.get("password")), session.csrf_token));
  });
  const confirm = submit(async (values) => {
    const enabled = await api.confirmTotp(String(values.get("code")), session.csrf_token);
    replaceSession(enabled.session);
    setSetup(null);
    setCodes(enabled.recovery_codes);
    setMessage(tr.account.twoStepOpened);
    setAttempt((value) => value + 1);
  });
  const close = submit(async (values) => {
    const { csrf_token } = session;
    await api.disableTotp(String(values.get("password")), String(values.get("code")), csrf_token);
    setClosing(false);
    setMessage(tr.account.twoStepClosed);
    setAttempt((value) => value + 1);
  });

  return (
    <section aria-labelledby="two-step-title">
      <h2 id="two-step-title">{tr.account.twoStep}</h2>
      <div className="settings">
        {message !== null && <Notice kind="info">{message}</Notice>}
        {failure !== null && (
          <Notice
            kind="error"
            onRetry={
              status === null
                ? () => {
                    setFailure(null);
                    setAttempt((value) => value + 1);
                  }
                : undefined
            }
          >
            {failure}
          </Notice>
        )}
        {codes !== null ? (
          <RecoveryCodes codes={codes} onDone={() => setCodes(null)} />
        ) : setup !== null ? (
          <form className="step" onSubmit={confirm} method="post">
            <p>{tr.account.twoStepScan}</p>
            <QrCode value={setup.uri} label={tr.account.qr} />
            <label htmlFor="two-step-secret">{tr.account.twoStepManual}</label>
            <input
              id="two-step-secret"
              value={setup.secret}
              readOnly
              onFocus={(event) => event.target.select()}
            />
            <label htmlFor="two-step-code">{tr.account.twoStepCode}</label>
            <CodeInput id="two-step-code" numeric />
            <span className="actions">
              <button type="submit" className="primary" disabled={busy}>
                {tr.account.twoStepConfirm}
              </button>
              <button type="button" disabled={busy} onClick={() => setSetup(null)}>
                {tr.account.cancel}
              </button>
            </span>
          </form>
        ) : status === null ? null : status.enabled_at === null ? (
          <form className="step" onSubmit={start} method="post">
            <p>{tr.account.twoStepHint}</p>
            <PasswordInput
              label={tr.account.yourPassword}
              name="password"
              autoComplete="current-password"
            />
            <button type="submit" className="primary" disabled={busy}>
              {tr.account.twoStepStart}
            </button>
          </form>
        ) : (
          <>
            <p>
              <strong>{tr.account.twoStepOn(timestamp(status.enabled_at))}</strong>
            </p>
            <p>{tr.account.codesLeft(status.recovery_codes_left)}</p>
            {status.recovery_codes_left < FEW_CODES && (
              <Notice kind="info">{tr.account.fewCodes}</Notice>
            )}
            {closing ? (
              <form className="step" onSubmit={close} method="post">
                <p>{tr.account.twoStepCloseHint}</p>
                <PasswordInput
                  label={tr.account.yourPassword}
                  name="password"
                  autoComplete="current-password"
                />
                <label htmlFor="two-step-code">{tr.account.anyCode}</label>
                <CodeInput id="two-step-code" />
                <span className="actions">
                  <button type="button" disabled={busy} onClick={() => setClosing(false)}>
                    {tr.account.cancel}
                  </button>
                  <button type="submit" className="danger" disabled={busy}>
                    {tr.account.twoStepClose}
                  </button>
                </span>
              </form>
            ) : (
              <button type="button" className="danger" onClick={() => setClosing(true)}>
                {tr.account.twoStepClose}
              </button>
            )}
          </>
        )}
      </div>
    </section>
  );
}

function CodeInput({ id, numeric = false }: { id: string; numeric?: boolean }) {
  return (
    <input
      id={id}
      name="code"
      autoComplete="one-time-code"
      inputMode={numeric ? "numeric" : undefined}
      autoCapitalize="none"
      spellCheck={false}
      required
      maxLength={64}
    />
  );
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      setCopied(true);
    } catch {
      // Pano izni yoksa kişi listeden kendisi kopyalar.
    }
  }

  return (
    <div className="step" role="group" aria-label={tr.account.recovery}>
      <h3>{tr.account.recovery}</h3>
      <p>{tr.account.recoveryHint}</p>
      <ul className="codes">
        {codes.map((code) => (
          <li key={code}>
            <code>{code}</code>
          </li>
        ))}
      </ul>
      <span className="actions">
        <button type="button" onClick={() => void copy()}>
          {copied ? tr.actions.copied : tr.account.copyCodes}
        </button>
        <button type="button" className="primary" onClick={onDone}>
          {tr.account.saved}
        </button>
      </span>
    </div>
  );
}
