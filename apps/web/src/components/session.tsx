"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { Session } from "@/lib/contract";
import { goToLogin } from "@/lib/navigation";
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
        {children}
      </ReplaceContext.Provider>
    </SessionContext.Provider>
  );
}
