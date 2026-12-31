import type { DocumentRecord } from "@/lib/contract";
import { tr } from "@/messages/tr";

export function isWorking({ status }: DocumentRecord): boolean {
  return status === "queued" || status === "processing";
}

export function StatusBadge({ document }: { document: DocumentRecord }) {
  const { stage, error_code } = document.latest_job;
  let detail: string | null = null;
  if (document.status === "processing" && stage) detail = tr.stage[stage];
  if (document.status === "failed" && error_code) detail = tr.error[error_code];
  return (
    <span className="status">
      <span className={`badge ${document.status}`}>{tr.status[document.status]}</span>
      {detail !== null && <small>{detail}</small>}
    </span>
  );
}
