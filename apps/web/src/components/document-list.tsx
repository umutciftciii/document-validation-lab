"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api, failureMessage } from "@/lib/api";
import type { DocumentRecord, DocumentStatus } from "@/lib/contract";
import { expiringAt } from "@/lib/expiry";
import { timestamp } from "@/lib/format";
import { documentTypeLabel } from "@/messages/schema-labels";
import { tr } from "@/messages/tr";

import { useFiling } from "./filing";
import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";
import { StatusBadge, isWorking } from "./status-badge";
import { UploadPanel } from "./upload-panel";

const PAGE = 25;
const MAX_PAGE = 100;
const REFRESH_MS = 2000;

interface Listing {
  flowId: string | null;
  status: DocumentStatus | null;
  items: DocumentRecord[];
  cursor: string | null;
}

function Expiry({ document }: { document: DocumentRecord }) {
  const at = expiringAt(document);
  return at === null ? null : <small className="expiry">{tr.deletion.soonShort(timestamp(at))}</small>;
}

/** Yenilenen baş kısmı, daha önce yüklenmiş eski belgelerle birleştirir. */
export function merge(fresh: Listing, old: Listing | null): Listing {
  const last = fresh.items.at(-1);
  if (old === null || old.status !== fresh.status || old.flowId !== fresh.flowId || fresh.cursor === null || last === undefined) {
    return fresh;
  }
  const position = old.items.findIndex(({ id }) => id === last.id);
  const rest = position < 0 ? [] : old.items.slice(position + 1);
  return rest.length === 0 ? fresh : { ...fresh, items: [...fresh.items, ...rest], cursor: old.cursor };
}

export function DocumentList() {
  const session = useSession();
  const { flows, flowId } = useFiling();
  const [status, setStatus] = useState<DocumentStatus | null>(null);
  const [listing, setListing] = useState<Listing | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [refresh, setRefresh] = useState({ round: 0, limit: PAGE });

  useEffect(() => {
    const controller = new AbortController();
    api.documents({ status, flowId, limit: refresh.limit }, controller.signal).then(
      ({ items, next_cursor }) => {
        setFailure(null);
        setListing((old) => merge({ status, flowId, items, cursor: next_cursor }, old));
      },
      (error: unknown) => {
        if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
      },
    );
    return () => controller.abort();
  }, [status, flowId, refresh]);

  const shown = listing?.status === status && listing.flowId === flowId ? listing : null;
  const count = shown?.items.length ?? 0;
  const working = shown?.items.some(isWorking) ?? false;

  function reload() {
    const limit = Math.min(MAX_PAGE, Math.max(PAGE, count));
    setRefresh(({ round }) => ({ round: round + 1, limit }));
  }

  useEffect(() => {
    if (!working) return;
    const limit = Math.min(MAX_PAGE, Math.max(PAGE, count));
    const timer = setTimeout(() => setRefresh(({ round }) => ({ round: round + 1, limit })), REFRESH_MS);
    return () => clearTimeout(timer);
  }, [working, count, listing, failure]);

  async function more(current: Listing, cursor: string) {
    try {
      const page = await api.documents({ status, flowId, limit: PAGE, cursor });
      setListing((old) =>
        // Bu arada filtre veya liste değiştiyse gelen sayfa artık buraya ait değildir.
        old?.cursor === cursor && old.status === current.status && old.flowId === current.flowId
          ? { ...old, items: [...old.items, ...page.items], cursor: page.next_cursor }
          : old,
      );
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(failureMessage(error));
    }
  }

  const canUpload = session.role !== "viewer";
  return (
    <main className="content">
      <div className="heading">
        <h1>{flows.find(({ id }) => id === flowId)?.name ?? tr.documents.title}</h1>
        <label>
          {tr.documents.filter}
          <select
            value={status ?? ""}
            onChange={(event) => setStatus((event.target.value || null) as DocumentStatus | null)}
          >
            <option value="">{tr.documents.all}</option>
            {Object.entries(tr.status).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {canUpload && <UploadPanel folder={flowId} onUploaded={reload} />}
      {failure !== null && (
        <Notice kind="error" onRetry={reload}>
          {failure}
        </Notice>
      )}
      {shown === null && failure === null && <p role="status">{tr.documents.loading}</p>}
      {shown !== null && count === 0 && (
        <div className="empty">
          <strong>{status === null && flowId === null ? tr.documents.empty : tr.documents.emptyFilter}</strong>
          {status === null && flowId === null && <p>{canUpload ? tr.documents.emptyHint : tr.documents.emptyViewer}</p>}
        </div>
      )}
      {shown !== null && count > 0 && (
        <>
          <DocumentTable items={shown.items} />
          {shown.cursor !== null && (
            <button type="button" className="more" onClick={() => more(shown, shown.cursor ?? "")}>
              {tr.actions.more}
            </button>
          )}
        </>
      )}
    </main>
  );
}

function DocumentTable({ items }: { items: DocumentRecord[] }) {
  return (
    <table className="documents card">
      <thead>
        <tr>
          <th scope="col">{tr.documents.name}</th>
          <th scope="col">{tr.documents.filter}</th>
          <th scope="col">{tr.documents.type}</th>
          <th scope="col" className="number">
            {tr.documents.pages}
          </th>
          <th scope="col">{tr.documents.uploaded}</th>
        </tr>
      </thead>
      <tbody>
        {items.map((document) => (
          <tr key={document.id}>
            <th scope="row">
              <Link href={`/belgeler/${document.id}`} className="filename">
                {document.filename}
              </Link>
            </th>
            <td>
              <StatusBadge document={document} />
            </td>
            <td>{documentTypeLabel(document.document_type)}</td>
            <td className="number">{document.page_count ?? "–"}</td>
            <td>
              <time dateTime={document.created_at}>{timestamp(document.created_at)}</time>
              <Expiry document={document} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
