"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

export function DeleteDocument({ id }: { id: string }) {
  const session = useSession();
  const router = useRouter();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  if (session.role !== "owner" && session.role !== "admin") return null;

  async function remove() {
    setBusy(true);
    setFailure(null);
    try {
      await api.remove(id, session.csrf_token);
    } catch (error) {
      // Belge bu arada silindiyse istenen zaten olmuştur.
      if (!(error instanceof ApiFailure && [404, 410].includes(error.status))) {
        if (!handleSignedOut(error)) setFailure(error);
        setBusy(false);
        return;
      }
    }
    router.push("/");
  }

  if (!asking) {
    return (
      <button type="button" className="quiet danger" onClick={() => setAsking(true)}>
        {tr.deletion.start}
      </button>
    );
  }
  return (
    <div className="confirm" role="group" aria-label={tr.deletion.start}>
      <p>{tr.deletion.warning}</p>
      {failure !== null && <Notice kind="error">{failureMessage(failure)}</Notice>}
      <button type="button" disabled={busy} autoFocus onClick={() => setAsking(false)}>
        {tr.deletion.cancel}
      </button>
      <button type="button" className="danger" disabled={busy} onClick={() => void remove()}>
        {busy ? tr.deletion.deleting : tr.deletion.confirm}
      </button>
    </div>
  );
}
