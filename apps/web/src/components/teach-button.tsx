"use client";

import { useEffect, useState } from "react";

import { ApiFailure, api, failureMessage } from "@/lib/api";
import type { ExtractionResult, SchemaExample } from "@/lib/contract";
import { tr } from "@/messages/tr";

import { useFiling } from "./filing";
import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

interface Props {
  documentId: string;
  schema: ExtractionResult["schema"];
}

/** Onaylanan belgeyi, aynı tasarımdaki sonraki belgeler için örnek yapar. */
export function TeachButton({ documentId, schema }: Props) {
  const session = useSession();
  const { schemas } = useFiling();
  const [examples, setExamples] = useState<SchemaExample[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const manager = session.role === "owner" || session.role === "admin";
  const schemaId = schemas.find(
    ({ definition }) => definition.name === schema.name && definition.version === schema.version,
  )?.id;

  useEffect(() => {
    if (!manager || schemaId === undefined) return;
    const controller = new AbortController();
    api.examples(schemaId, controller.signal).then(setExamples, (error: unknown) => {
      if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
    });
    return () => controller.abort();
  }, [manager, schemaId]);

  if (!manager || schemaId === undefined || (examples === null && failure === null)) return null;

  async function add(target: string) {
    setBusy(true);
    setFailure(null);
    try {
      const added = await api.addExample(target, documentId, session.csrf_token);
      setExamples((known) => [added, ...(known ?? [])]);
    } catch (error) {
      const refused = error instanceof ApiFailure && error.code === "INVALID_STATE";
      if (!handleSignedOut(error)) setFailure(refused ? tr.types.refused : failureMessage(error));
    }
    setBusy(false);
  }

  const taught = examples?.some(({ document_id }) => document_id === documentId) ?? false;
  return (
    <div className="teach">
      <p role="status">
        {taught ? (
          <>
            <strong>{tr.types.taught}</strong> {tr.types.taughtHint}
          </>
        ) : (
          tr.types.teachHint
        )}
      </p>
      {!taught && examples !== null && (
        <button
          type="button"
          className="primary"
          disabled={busy}
          onClick={() => void add(schemaId)}
        >
          {tr.types.teach}
        </button>
      )}
      {failure !== null && <Notice kind="error">{failure}</Notice>}
    </div>
  );
}
