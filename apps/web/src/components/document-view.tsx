"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { ApiFailure, api, documentPath, failureMessage } from "@/lib/api";
import type { DocumentRecord, ExtractionResult } from "@/lib/contract";
import { cells } from "@/lib/result";
import { documentTypeLabel } from "@/messages/schema-labels";
import { tr } from "@/messages/tr";

import { FieldPanel } from "./field-panel";
import { Notice } from "./notice";
import { PageViewer } from "./page-viewer";
import { handleSignedOut } from "./session";
import { StatusBadge, isWorking } from "./status-badge";

const REFRESH_MS = 1500;

interface Loaded {
  document: DocumentRecord;
  result: ExtractionResult | null;
}

async function load(id: string, signal: AbortSignal): Promise<Loaded> {
  const document = await api.document(id, signal);
  const ready = !isWorking(document) && document.status !== "failed";
  return { document, result: ready ? await api.result(id, signal) : null };
}

export function DocumentView({ id }: { id: string }) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  const [round, setRound] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    load(id, controller.signal).then(
      (value) => {
        setFailure(null);
        setLoaded(value);
      },
      (error: unknown) => {
        if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(error);
      },
    );
    return () => controller.abort();
  }, [id, round]);

  const working = loaded !== null && isWorking(loaded.document);
  useEffect(() => {
    if (!working) return;
    const timer = setTimeout(() => setRound((value) => value + 1), REFRESH_MS);
    return () => clearTimeout(timer);
  }, [working, loaded, failure]);

  const gone = failure instanceof ApiFailure && [404, 410].includes(failure.status);
  return (
    <main className="document">
      <nav>
        <Link href="/">← {tr.actions.backToList}</Link>
      </nav>
      {failure !== null && (
        <Notice kind="error" onRetry={gone ? undefined : () => setRound(round + 1)}>
          {failureMessage(failure)}
        </Notice>
      )}
      {loaded === null && failure === null && <p role="status">{tr.document.loading}</p>}
      {loaded !== null && !gone && <Details {...loaded} />}
    </main>
  );
}

function Details({ document, result }: Loaded) {
  return (
    <>
      <div className="heading">
        <h1 className="filename">{document.filename}</h1>
        <StatusBadge document={document} />
        {result !== null && (
          <>
            <span>{documentTypeLabel(result.document_type)}</span>
            <span>{tr.document.revision(result.revision)}</span>
            <a href={`${documentPath(document.id)}/result`} download={`${document.id}.json`}>
              {tr.actions.downloadJson}
            </a>
          </>
        )}
      </div>
      {isWorking(document) && <Notice kind="info">{tr.document.working}</Notice>}
      {document.status === "failed" && (
        <Notice kind="error">
          <strong>{tr.document.failed}.</strong>{" "}
          {tr.error[document.latest_job.error_code ?? "INTERNAL_ERROR"]}
        </Notice>
      )}
      {result !== null && <Result document={document} result={result} />}
    </>
  );
}

function Result({ document, result }: { document: DocumentRecord; result: ExtractionResult }) {
  const [selected, setSelected] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const all = useMemo(() => cells(result), [result]);

  /** Seçilen alanın kaynağı başka sayfadaysa görüntü o sayfaya geçer. */
  function select(path: string) {
    setSelected(path);
    const source = all.find((cell) => cell.path === path)?.field.evidence;
    if (source?.page) setPage(source.page);
  }

  return (
    <div className="split">
      <PageViewer
        documentId={document.id}
        pageCount={document.page_count ?? 0}
        page={page}
        onPage={setPage}
        cells={all}
        schema={result.schema.name}
        selected={selected}
        onSelect={select}
      />
      <FieldPanel result={result} selected={selected} onSelect={select} />
    </div>
  );
}
