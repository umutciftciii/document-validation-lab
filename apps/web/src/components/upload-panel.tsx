"use client";

import { useEffect, useRef, useState, type DragEvent } from "react";

import { api, failureMessage } from "@/lib/api";
import type { Flow } from "@/lib/contract";
import { tr } from "@/messages/tr";

import { Notice } from "./notice";
import { handleSignedOut, useSession } from "./session";

const MAX_FILE_BYTES = 15 * 1024 * 1024;
const TYPES = ["application/pdf", "image/jpeg", "image/png", "text/xml", "application/xml"];

interface Upload {
  /** Idempotency-Key: yeniden denemede aynı kalır, belge iki kez oluşmaz. */
  key: string;
  file: File;
  flowId: string;
  state: "waiting" | "sending" | "failed";
  message?: string;
}

function problem(file: File): string | null {
  if (!TYPES.includes(file.type)) return tr.error.DOCUMENT_UNSUPPORTED;
  if (file.size > MAX_FILE_BYTES) return tr.error.FILE_TOO_LARGE;
  return file.size === 0 ? tr.error.DOCUMENT_REJECTED : null;
}

interface UploadPanelProps {
  /** Açık dosya; seçiliyse belge oraya yüklenir. */
  folder: string | null;
  onUploaded: () => void;
}

export function UploadPanel({ folder, onUploaded }: UploadPanelProps) {
  const { csrf_token } = useSession();
  const [flows, setFlows] = useState<Flow[] | null>(null);
  const [chosen, setChosen] = useState("");
  const flowId = folder ?? chosen;
  const [failure, setFailure] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [uploaded, setUploaded] = useState(0);
  const [over, setOver] = useState(false);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.flows(controller.signal).then(
      ({ items }) => {
        const active = items.filter((flow) => flow.status === "active");
        setFailure(null);
        setFlows(active);
        setChosen(active[0]?.id ?? "");
      },
      (error: unknown) => {
        if (!controller.signal.aborted && !handleSignedOut(error)) setFailure(failureMessage(error));
      },
    );
    return () => controller.abort();
  }, [attempt]);

  function change(key: string, update: Partial<Upload>) {
    setUploads((all) => all.map((item) => (item.key === key ? { ...item, ...update } : item)));
  }

  function remove(key: string) {
    setUploads((all) => all.filter((item) => item.key !== key));
  }

  /** Dosyalar sırayla gider; biri düşerse ötekiler sürer. */
  function send(upload: Upload) {
    queue.current = queue.current.then(async () => {
      change(upload.key, { state: "sending" });
      try {
        await api.upload(upload.file, upload.flowId, upload.key, csrf_token);
        remove(upload.key); // artık belge listesinde
        setUploaded((count) => count + 1);
        onUploaded();
      } catch (error) {
        if (!handleSignedOut(error)) {
          change(upload.key, { state: "failed", message: failureMessage(error) });
        }
      }
    });
  }

  function add(files: FileList | null) {
    const added = Array.from(files ?? []).map((file): Upload => {
      const message = problem(file);
      const base = { key: crypto.randomUUID(), file, flowId };
      return message === null ? { ...base, state: "waiting" } : { ...base, state: "failed", message };
    });
    setUploads((all) => [...added, ...all]);
    added.filter((item) => item.state === "waiting").forEach(send);
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    add(event.dataTransfer.files);
  }

  if (failure !== null) {
    return (
      <Notice kind="error" onRetry={() => setAttempt(attempt + 1)}>
        {failure}
      </Notice>
    );
  }
  if (flows?.length === 0) return <Notice kind="info">{tr.upload.noFlow}</Notice>;
  return (
    <section className="upload" aria-label={tr.upload.choose}>
      <div
        className={over ? "drop over" : "drop"}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={flowId ? drop : (event) => event.preventDefault()}
      >
        <svg viewBox="0 0 74 64" width="74" height="64" aria-hidden="true">
          <path className="back" d="M8 12h24l7 8h27v40H8z" />
          <path className="sheet" d="M20 2h28l8 8v38H20z" />
          <path className="corner" d="M48 2v8h8z" />
          <path className="front" d="M8 28h58v34H8z" />
          <path className="arrow" d="M37 55V39M30 45l7-7 7 7" />
        </svg>
        <div>
          <strong>{tr.upload.drop}</strong>
          <small>{tr.upload.limits}</small>
        </div>
        {folder === null && flows !== null && flows.length > 1 && (
          <label>
            {tr.upload.flow}
            <select value={flowId} onChange={(event) => setChosen(event.target.value)}>
              {flows.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
        )}
        <input
          ref={input}
          type="file"
          hidden
          multiple
          accept={TYPES.join(",")}
          aria-label={tr.upload.choose}
          onChange={(event) => {
            add(event.target.files);
            event.target.value = ""; // aynı dosya yeniden seçilebilsin
          }}
        />
        <button type="button" className="primary" disabled={!flowId} onClick={() => input.current?.click()}>
          {tr.upload.choose}
        </button>
      </div>
      <p role="status">{uploaded > 0 && tr.upload.uploaded(uploaded)}</p>
      {uploads.length > 0 && (
        <ul aria-label={tr.upload.listLabel} aria-live="polite">
          {uploads.map((item) => (
            <li key={item.key} className={item.state}>
              <span className="filename">{item.file.name}</span>
              <span>{item.state === "failed" ? item.message : tr.upload[item.state]}</span>
              {item.state === "failed" && problem(item.file) === null && (
                <button type="button" onClick={() => send(item)}>
                  {tr.actions.retry}
                </button>
              )}
              {item.state === "failed" && (
                <button type="button" className="quiet" onClick={() => remove(item.key)}>
                  {tr.actions.dismiss}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
