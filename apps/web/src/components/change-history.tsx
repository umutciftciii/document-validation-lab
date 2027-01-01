"use client";

import { useEffect, useState } from "react";

import { api, failureMessage } from "@/lib/api";
import type { ExtractionResult, ReviewChange } from "@/lib/contract";
import { fieldAt } from "@/lib/draft";
import { fieldValue, timestamp } from "@/lib/format";
import { pathLabel } from "@/lib/path-label";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

interface Listing {
  items: ReviewChange[];
  next: string | null;
}

/** Açılınca yüklenir; yeni revizyonda baştan yüklensin diye `key` ile yenilenir. */
export function ChangeHistory({ result }: { result: ExtractionResult }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="history" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{tr.review.history}</summary>
      {open && <Changes result={result} />}
    </details>
  );
}

function Changes({ result }: { result: ExtractionResult }) {
  const { user } = useSession();
  const [listing, setListing] = useState<Listing | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const id = result.document_id;

  useEffect(() => {
    const controller = new AbortController();
    api.changes(id, cursor, controller.signal).then(
      ({ items, next_cursor }) => {
        setFailure(null);
        setListing((old) => ({
          items: cursor === null ? items : [...(old?.items ?? []), ...items],
          next: next_cursor,
        }));
      },
      (error: unknown) => {
        if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(error);
      },
    );
    return () => controller.abort();
  }, [id, cursor, attempt]);

  function shown(path: string, value: ReviewChange["old_value"]): string {
    return fieldValue({ value, value_type: fieldAt(result, path).value_type }) ?? tr.review.empty;
  }
  function actor({ actor_type, actor_id }: ReviewChange): string {
    if (actor_type === "api_key") return tr.review.apiKey;
    return actor_id === user.id ? tr.review.you : tr.review.otherUser;
  }

  return (
    <>
      {failure !== null && (
        <Notice kind="error" onRetry={() => setAttempt(attempt + 1)}>
          {failureMessage(failure)}
        </Notice>
      )}
      {listing === null && failure === null && <p role="status">{tr.review.loadingHistory}</p>}
      <ol>
        {listing?.items.map((change) => (
          <li key={change.id}>
            <strong>{pathLabel(result.schema.name, change.path)}</strong>:{" "}
            <del>{shown(change.path, change.old_value)}</del> →{" "}
            <ins>{shown(change.path, change.new_value)}</ins>
            <small>
              {[
                actor(change),
                timestamp(change.created_at),
                tr.document.revision(change.revision),
                change.reason,
              ]
                .filter(Boolean)
                .join(" · ")}
            </small>
          </li>
        ))}
      </ol>
      {listing !== null && listing.next !== null && (
        <button type="button" onClick={() => setCursor(listing.next)}>
          {tr.actions.more}
        </button>
      )}
    </>
  );
}
