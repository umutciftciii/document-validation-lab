"use client";

import { useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import { goTo } from "@/lib/navigation";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";

interface Tenant {
  id: string;
  name: string;
}

function message(error: unknown): string {
  if (error instanceof ApiFailure && error.code === "TOTP_INVALID") return tr.login.wrongCode;
  if (error instanceof ApiFailure && error.status === 401) return tr.login.wrong;
  if (error instanceof ApiFailure && error.status === 429) {
    return tr.login.tooMany(Math.ceil((error.retryAfter ?? 60) / 60));
  }
  return failureMessage(error);
}

export function LoginForm({ returnTo }: { returnTo: string }) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [codeAsked, setCodeAsked] = useState(false);
  const [tenants, setTenants] = useState<Tenant[]>([]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const tenant = form.get("tenant");
    const code = form.get("code");
    setBusy(true);
    setFailure(null);
    try {
      await api.login({
        email: String(form.get("email")),
        password: String(form.get("password")),
        ...(code ? { code: String(code) } : {}),
        ...(tenant ? { tenant_id: String(tenant) } : {}),
      });
      goTo(returnTo);
    } catch (error) {
      const choices = error instanceof ApiFailure ? error.details.tenants : undefined;
      if (Array.isArray(choices)) {
        setTenants(choices as Tenant[]);
        setFailure(tr.login.chooseTenant);
      } else if (error instanceof ApiFailure && error.code === "TOTP_REQUIRED") {
        setCodeAsked(true);
      } else {
        setFailure(message(error));
      }
      setBusy(false);
    }
  }

  return (
    // method="post": betik çalışmadan gönderilirse parola adres çubuğuna yazılmaz.
    <form onSubmit={submit} method="post">
      <label>
        {tr.login.email}
        <input name="email" type="email" autoComplete="username" required maxLength={254} />
      </label>
      <label>
        {tr.login.password}
        <input name="password" type="password" autoComplete="current-password" required maxLength={256} />
      </label>
      {codeAsked && (
        <>
          <label>
            {tr.login.code}
            <input
              name="code"
              autoComplete="one-time-code"
              autoCapitalize="none"
              spellCheck={false}
              aria-describedby="code-hint"
              autoFocus
              required
              maxLength={64}
            />
          </label>
          <p id="code-hint">{tr.login.codeHint}</p>
        </>
      )}
      {tenants.length > 0 && (
        <label>
          {tr.login.tenant}
          <select name="tenant">
            {tenants.map(({ id, name }) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
      )}
      {failure !== null && <Notice kind="error">{failure}</Notice>}
      <button type="submit" className="primary" disabled={busy}>
        {busy ? tr.actions.signingIn : tr.actions.signIn}
      </button>
    </form>
  );
}
