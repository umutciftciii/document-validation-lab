"use client";

import { useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import { goTo } from "@/lib/navigation";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { PasswordInput } from "./password-input";
import { handleSignedOut, useReplaceSession, useSession } from "./session";

function explain(error: unknown): string {
  if (!(error instanceof ApiFailure)) return failureMessage(error);
  if (error.code === "FORBIDDEN") return tr.account.wrong;
  if (error.status === 422) return tr.account.invalid;
  if (error.status === 429) return tr.login.tooMany(Math.ceil((error.retryAfter ?? 60) / 60));
  return error.message;
}

export function Account() {
  const session = useSession();
  const replaceSession = useReplaceSession();
  const [failure, setFailure] = useState<string | null>(null);
  const [closeFailure, setCloseFailure] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);
  const [busy, setBusy] = useState(false);

  async function change(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    setBusy(true);
    setChanged(false);
    setFailure(null);
    try {
      const fresh = await api.changePassword(
        {
          current_password: String(values.get("current")),
          new_password: String(values.get("next")),
        },
        session.csrf_token,
      );
      replaceSession(fresh);
      form.reset();
      setChanged(true);
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(explain(error));
    }
    setBusy(false);
  }

  async function closeAll() {
    setCloseFailure(null);
    try {
      await api.logoutAll(session.csrf_token);
      goTo("/giris");
    } catch (error) {
      if (!handleSignedOut(error)) setCloseFailure(failureMessage(error));
    }
  }

  return (
    <>
      <section aria-labelledby="password-title">
        <h2 id="password-title">{tr.account.password}</h2>
        <form className="settings" onSubmit={change} method="post">
          <p>{tr.account.passwordHint}</p>
          <input
            name="email"
            type="email"
            autoComplete="username"
            value={session.user.email}
            readOnly
            hidden
          />
          <PasswordInput
            label={tr.account.current}
            name="current"
            autoComplete="current-password"
          />
          <PasswordInput
            label={tr.account.next}
            name="next"
            hint={tr.account.rule}
            autoComplete="new-password"
          />
          {failure !== null && <Notice kind="error">{failure}</Notice>}
          {changed && <Notice kind="info">{tr.account.changed}</Notice>}
          <button type="submit" className="primary" disabled={busy}>
            {tr.account.change}
          </button>
        </form>
      </section>
      <section aria-labelledby="sessions-title">
        <h2 id="sessions-title">{tr.account.sessions}</h2>
        <div className="settings">
          <p>{tr.account.sessionsHint}</p>
          {closeFailure !== null && <Notice kind="error">{closeFailure}</Notice>}
          <button type="button" className="danger" onClick={() => void closeAll()}>
            {tr.account.closeAll}
          </button>
        </div>
      </section>
    </>
  );
}
