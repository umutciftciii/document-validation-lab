"use client";

import Link from "next/link";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { Session } from "@/lib/contract";
import { goTo, goToLogin } from "@/lib/navigation";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";

const SessionContext = createContext<Session | null>(null);

const ReplaceContext = createContext<(session: Session) => void>(() => undefined);

/** Parola değişince API yeni oturum açar; sonraki istekler onun CSRF belirtecini taşımalıdır. */
export function useReplaceSession(): (session: Session) => void {
  return useContext(ReplaceContext);
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (session === null) throw new Error("oturum yok");
  return session;
}

/** Oturumu kapanmış kullanıcıyı girişe gönderir. Hata oturumla ilgiliyse true döner. */
export function handleSignedOut(error: unknown): boolean {
  if (!(error instanceof ApiFailure) || error.status !== 401) return false;
  goToLogin();
  return true;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.me(controller.signal).then(
      (value) => {
        setFailure(null);
        setSession(value);
      },
      (error: unknown) => {
        if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
      },
    );
    return () => controller.abort();
  }, [attempt]);

  if (session === null) {
    return failure === null ? null : (
      <main className="content">
        <Notice kind="error" onRetry={() => setAttempt(attempt + 1)}>
          {failure}
        </Notice>
      </main>
    );
  }
  return (
    <SessionContext.Provider value={session}>
      <ReplaceContext.Provider value={setSession}>
        <Header session={session} />
        {children}
      </ReplaceContext.Provider>
    </SessionContext.Provider>
  );
}

function Header({ session }: { session: Session }) {
  const [failure, setFailure] = useState<string | null>(null);

  async function signOut() {
    try {
      await api.logout(session.csrf_token);
      goTo("/giris");
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(failureMessage(error));
    }
  }

  return (
    <header className="bar">
      <Link href="/" className="brand">
        {tr.product}
      </Link>
      <span className="tenant">{session.tenant.name}</span>
      <span className="user">
        {session.user.email} · {tr.role[session.role]}
      </span>
      <Link href="/hesap">{tr.account.title}</Link>
      {(session.role === "owner" || session.role === "admin") && (
        <>
          <Link href="/uyeler">{tr.members.title}</Link>
          <Link href="/api-anahtarlari">{tr.apiKeys.title}</Link>
        </>
      )}
      {(session.role === "owner" || session.role === "admin" || session.role === "developer") && (
        <Link href="/webhooklar">{tr.webhooks.title}</Link>
      )}
      <Link href="/ayarlar">{tr.settings.title}</Link>
      {failure !== null && <span role="alert">{failure}</span>}
      <button type="button" className="quiet" onClick={signOut}>
        {tr.actions.signOut}
      </button>
    </header>
  );
}
