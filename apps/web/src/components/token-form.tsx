"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { InvitationInfo, PasswordResetInfo } from "@/lib/contract";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { PasswordInput } from "./password-input";

type Opened =
  | { kind: "invitation"; token: string; info: InvitationInfo }
  | { kind: "reset"; token: string; info: PasswordResetInfo };

async function open(kind: Opened["kind"], token: string): Promise<Opened> {
  if (token === "") throw new ApiFailure(404, "NOT_FOUND");
  return kind === "invitation"
    ? { kind, token, info: await api.invitation(token) }
    : { kind, token, info: await api.passwordReset(token) };
}

function explain(error: unknown): string {
  if (!(error instanceof ApiFailure)) return failureMessage(error);
  if (error.status === 401) return tr.link.wrong;
  if (error.status === 404) return tr.link.unusable;
  if (error.status === 422) return tr.link.weak;
  if (error.status === 429) return tr.login.tooMany(Math.ceil((error.retryAfter ?? 60) / 60));
  return error.message;
}

/**
 * Davet ve parola bağlantısı. Belirteç adresin `#` sonrasındadır: tarayıcı o bölümü sunucuya
 * göndermez, böylece erişim günlüklerine düşmez. Okununca adresten ve geçmişten de silinir.
 */
export function TokenForm({ kind }: { kind: Opened["kind"] }) {
  const [opened, setOpened] = useState<Opened | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    let token = "";
    function read() {
      const fragment = window.location.hash.slice(1);
      if (fragment === "" && token !== "") return;
      token = fragment;
      open(kind, token).then(
        (value) => {
          if (token !== value.token) return;
          window.history.replaceState(null, "", window.location.pathname);
          setFailure(null);
          setDone(false);
          setOpened(value);
        },
        (error: unknown) => {
          setOpened(null);
          setFailure(explain(error));
        },
      );
    }
    read();
    window.addEventListener("hashchange", read); // aynı sekmeye başka bir bağlantı yapıştırılırsa
    return () => window.removeEventListener("hashchange", read);
  }, [kind]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (opened === null) return;
    const password = String(new FormData(event.currentTarget).get("password"));
    setBusy(true);
    setFailure(null);
    try {
      await (kind === "invitation"
        ? api.acceptInvitation(opened.token, password)
        : api.acceptPasswordReset(opened.token, password));
      setDone(true);
    } catch (error) {
      if (error instanceof ApiFailure && error.status === 404) setOpened(null);
      setFailure(explain(error));
    }
    setBusy(false);
  }

  if (done) {
    return (
      <>
        <Notice kind="info">{kind === "invitation" ? tr.link.joined : tr.link.saved}</Notice>
        <p>
          <Link href="/giris">{tr.actions.signIn}</Link>
        </p>
      </>
    );
  }
  if (opened === null) {
    return failure === null ? <p>{tr.link.loading}</p> : <Notice kind="error">{failure}</Notice>;
  }
  const { info } = opened;
  return (
    <form onSubmit={submit} method="post">
      <p>
        {opened.kind === "invitation"
          ? tr.link.invitedTo(info.tenant_name, tr.role[opened.info.role])
          : tr.link.resetFor(info.tenant_name)}
      </p>
      <label>
        {tr.login.email}
        <input name="email" type="email" autoComplete="username" value={info.email} readOnly />
      </label>
      <PasswordInput
        label={kind === "invitation" ? tr.login.password : tr.account.next}
        name="password"
        hint={kind === "invitation" ? tr.link.invitationHint : tr.account.rule}
        autoComplete="new-password"
      />
      {failure !== null && <Notice kind="error">{failure}</Notice>}
      <button type="submit" className="primary" disabled={busy}>
        {kind === "invitation" ? tr.link.accept : tr.link.save}
      </button>
    </form>
  );
}
