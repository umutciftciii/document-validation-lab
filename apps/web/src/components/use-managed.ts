"use client";

import { useEffect, useState } from "react";

import { ApiFailure, failureMessage } from "@/lib/api";

import type { OneTime } from "./one-time-value";
import { handleSignedOut } from "./session";

/** Yönetim ekranlarının ortak akışı: listeyi yükle, işlemi yap, sonucu söyle, listeyi yenile. */
export function useManaged<T>(
  /** Bileşen dışında tanımlı olmalıdır; değişirse liste yeniden yüklenir. */
  load: (signal: AbortSignal) => Promise<T>,
  { allowed, messages }: { allowed: boolean; messages: Partial<Record<number, string>> },
) {
  const [loaded, setLoaded] = useState<T | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [secret, setSecret] = useState<OneTime | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!allowed) return;
    const controller = new AbortController();
    const { signal } = controller;
    load(signal).then(setLoaded, (error: unknown) => {
      if (!signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
    });
    return () => controller.abort();
  }, [load, allowed, attempt]);

  function reload() {
    setAttempt((value) => value + 1);
  }

  /** `action` söylenecek cümleyi veya bir kez gösterilecek değeri döner. */
  async function act(action: () => Promise<string | OneTime>, conflict?: string): Promise<boolean> {
    setBusy(true);
    setFailure(null);
    setMessage(null);
    setSecret(null);
    try {
      const outcome = await action();
      if (typeof outcome === "string") setMessage(outcome);
      else setSecret(outcome);
      reload();
      return true;
    } catch (error) {
      if (handleSignedOut(error)) return false;
      const status = error instanceof ApiFailure ? error.status : 0;
      if (status === 404) reload();
      setFailure((status === 409 ? conflict : messages[status]) ?? failureMessage(error));
      return false;
    } finally {
      setBusy(false);
    }
  }

  function retry() {
    setFailure(null);
    reload();
  }

  return {
    loaded,
    failure,
    message,
    secret,
    busy,
    act,
    reload: retry,
    /** Liste hiç yüklenemediyse hatanın yanında sunulur. */
    retry: loaded === null ? retry : undefined,
  };
}
