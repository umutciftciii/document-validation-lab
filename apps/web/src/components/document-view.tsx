"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { ApiFailure, api, documentPath, failureMessage } from "@/lib/api";
import type { DocumentRecord, ErrorCode, ExtractionResult, ReviewRequest } from "@/lib/contract";
import { EMPTY, changeCount, firstWrong, rowOf, toRequest } from "@/lib/draft";
import { expiringAt } from "@/lib/expiry";
import { timestamp } from "@/lib/format";
import { cells } from "@/lib/result";
import { documentTypeLabel } from "@/messages/schema-labels";
import { tr } from "@/messages/tr";

import { ChangeHistory } from "./change-history";
import { DeleteDocument } from "./delete-document";
import { FieldPanel } from "./field-panel";
import { useFiling } from "./filing";
import { Notice } from "./notice";
import { PageViewer } from "./page-viewer";
import { ReviewBar } from "./review-bar";
import { handleSignedOut, useSession } from "./session";
import { TeachButton } from "./teach-button";
import { StatusBadge, isWorking } from "./status-badge";
import { useLeaveWarning } from "./use-leave-warning";

const REFRESH_MS = 1500;
/** Aynı dosyada yeniden çıkacak hatalar; yeniden denemek sonucu değiştirmez. */
const PERMANENT: ErrorCode[] = [
  "DOCUMENT_ENCRYPTED",
  "DOCUMENT_REJECTED",
  "DOCUMENT_UNSUPPORTED",
  "PAGE_LIMIT_EXCEEDED",
];

interface Loaded {
  document: DocumentRecord;
  result: ExtractionResult | null;
}

async function load(id: string, signal: AbortSignal): Promise<Loaded> {
  const document = await api.document(id, signal);
  const ready = !isWorking(document) && document.status !== "failed";
  return { document, result: ready ? await api.result(id, signal) : null };
}

function ExpiryNotice({ document }: { document: DocumentRecord }) {
  const at = expiringAt(document);
  return at === null ? null : <Notice kind="info">{tr.deletion.soon(timestamp(at))}</Notice>;
}

export function DocumentView({ id }: { id: string }) {
  const { open } = useFiling();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  const [round, setRound] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    load(id, controller.signal).then(
      (value) => {
        setFailure(null);
        setLoaded(value);
        open(value.document.flow_id);
      },
      (error: unknown) => {
        if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(error);
      },
    );
    return () => controller.abort();
  }, [id, round, open]);

  useEffect(() => () => open(null), [open]);

  const working = loaded !== null && isWorking(loaded.document);
  useEffect(() => {
    if (!working) return;
    const timer = setTimeout(() => setRound((value) => value + 1), REFRESH_MS);
    return () => clearTimeout(timer);
  }, [working, loaded, failure]);

  const gone = failure instanceof ApiFailure && [404, 410].includes(failure.status);
  return (
    <main className="document">
      <nav className="back">
        <Link href="/">← {tr.actions.backToList}</Link>
      </nav>
      {failure !== null && (
        <Notice kind="error" onRetry={gone ? undefined : () => setRound(round + 1)}>
          {failureMessage(failure)}
        </Notice>
      )}
      {loaded === null && failure === null && <p role="status">{tr.document.loading}</p>}
      {loaded !== null && !gone && (
        <Details
          {...loaded}
          onResult={(result) =>
            setLoaded({
              document: { ...loaded.document, status: result.status, revision: result.revision },
              result,
            })
          }
          onReload={() => setRound(round + 1)}
        />
      )}
    </main>
  );
}

interface Actions {
  onResult: (result: ExtractionResult) => void;
  onReload: () => void;
}

function Details({ document, result, ...actions }: Loaded & Actions) {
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
        <DeleteDocument id={document.id} />
      </div>
      <ExpiryNotice document={document} />
      {isWorking(document) && <Notice kind="info">{tr.document.working}</Notice>}
      {document.status === "failed" && (
        <Failed key={document.latest_job.id} document={document} onReload={actions.onReload} />
      )}
      {result !== null && <Decision result={result} />}
      {result?.status === "approved" && document.mime_type !== "application/xml" && (
        <TeachButton documentId={document.id} schema={result.schema} />
      )}
      {result !== null && <Result document={document} result={result} {...actions} />}
    </>
  );
}

function Failed({ document, onReload }: { document: DocumentRecord; onReload: () => void }) {
  const session = useSession();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const code = document.latest_job.error_code ?? "INTERNAL_ERROR";
  const offered = session.role !== "viewer" && !PERMANENT.includes(code) && !busy;

  async function retry() {
    setBusy(true);
    setFailure(null);
    try {
      await api.retry(document.id, session.csrf_token);
      onReload();
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(error);
      setBusy(false);
    }
  }

  return (
    <>
      <Notice kind="error" onRetry={offered ? () => void retry() : undefined}>
        <strong>{tr.document.failed}.</strong> {tr.error[code]}
      </Notice>
      {failure !== null && <Notice kind="error">{failureMessage(failure)}</Notice>}
    </>
  );
}

function Decision({ result }: { result: ExtractionResult }) {
  const { status, verified_at, decision_reason } = result;
  if (status === "needs_review") return null;
  const text =
    verified_at === null ? tr.review.rejected : tr.review.approved(timestamp(verified_at));
  return (
    <Notice kind="info">
      <strong>{text}</strong> {decision_reason}
    </Notice>
  );
}

interface ResultProps extends Actions {
  document: DocumentRecord;
  result: ExtractionResult;
}

function Result({ document, result, onResult, onReload }: ResultProps) {
  const session = useSession();
  const [selected, setSelected] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [draft, setDraft] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const all = useMemo(() => cells(result), [result]);
  const pending = changeCount(draft);
  const open =
    result.status === "needs_review" && ["owner", "admin", "reviewer"].includes(session.role);
  const editable = open && !result.reasons.includes("UNSUPPORTED_DOCUMENT_TYPE");
  useLeaveWarning(pending > 0);

  /** Seçilen alanın kaynağı başka sayfadaysa görüntü o sayfaya geçer. */
  function select(path: string | null) {
    setSelected(path);
    const source = all.find((cell) => cell.path === path)?.field.evidence;
    if (source?.page) setPage(source.page);
  }

  async function send(body: Omit<ReviewRequest, "expected_revision">) {
    setBusy(true);
    setFailure(null);
    try {
      const request = { ...body, expected_revision: result.revision } as ReviewRequest;
      const next = await api.review(document.id, request, session.csrf_token);
      setDraft(EMPTY);
      if (body.removed_rows) setSelected(null); // satır numaraları değişti
      setSaved(body.action === "save");
      onResult(next);
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(error);
    }
    setBusy(false);
  }

  async function confirmType() {
    setBusy(true);
    setFailure(null);
    try {
      await api.confirmType(document.id, result.revision, session.csrf_token);
      onReload();
    } catch (error) {
      if (!handleSignedOut(error)) setFailure(error);
      setBusy(false);
    }
  }

  function save() {
    const wrong = firstWrong(draft, result);
    if (wrong !== null) select(wrong);
    else void send({ action: "save", ...toRequest(draft, result) });
  }

  function reload() {
    setDraft(EMPTY);
    setSelected(null);
    setFailure(null);
    onReload();
  }

  const stale =
    failure instanceof ApiFailure && ["REVISION_CONFLICT", "INVALID_STATE"].includes(failure.code);
  return (
    <div className="split">
      <PageViewer
        documentId={document.id}
        pageCount={document.page_count ?? 0}
        xml={document.mime_type === "application/xml"}
        page={page}
        onPage={setPage}
        cells={all.filter(({ path }) => !draft.removed.includes(rowOf(path) ?? ""))}
        schema={result.schema.name}
        selected={selected}
        onSelect={select}
      />
      <div className="side">
        <FieldPanel
          result={result}
          selected={selected}
          onSelect={select}
          draft={draft}
          onDraft={editable && !busy ? setDraft : null}
        >
          {result.revision > 1 && session.role !== "developer" && (
            <ChangeHistory key={result.revision} result={result} />
          )}
        </FieldPanel>
        {failure !== null && (
          <Notice
            kind="error"
            onRetry={stale ? reload : undefined}
            retryLabel={tr.review.reload}
          >
            {stale ? tr.review.conflict : failureMessage(failure)}
          </Notice>
        )}
        {open && (
          <ReviewBar
            key={result.revision}
            result={result}
            saved={saved}
            pending={pending}
            busy={busy}
            onSave={save}
            onDiscard={() => {
              setDraft(EMPTY);
              setFailure(null);
              if (selected !== null && !all.some(({ path }) => path === selected)) select(null);
            }}
            onConfirmType={() => void confirmType()}
            onDecide={(action, reason) => void send({ action, ...(reason !== "" && { reason }) })}
          />
        )}
      </div>
    </div>
  );
}
