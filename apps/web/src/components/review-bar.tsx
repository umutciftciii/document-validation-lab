"use client";

import { useId, useState, type FormEvent } from "react";

import type { ExtractionResult, ReasonCode } from "@/lib/contract";
import { tr } from "@/messages/tr";

/** Kişinin gidermesi beklenmeyen nedenler. */
const STANDING: ReasonCode[] = ["REVIEW_REQUIRED_BY_POLICY", "MOCK_EXTRACTOR"];

type Decision = "approve" | "reject";

interface ReviewBarProps {
  result: ExtractionResult;
  pending: number;
  busy: boolean;
  /** Son işlem kaydetmeydi. */
  saved: boolean;
  onSave: () => void;
  onDiscard: () => void;
  /** Başka tür sayılan belgeyi Flow'un türünde işletir. */
  onConfirmType: () => void;
  onDecide: (action: Decision, reason: string) => void;
}

export function ReviewBar(props: ReviewBarProps) {
  const { result, pending, busy, saved, onSave, onDiscard, onConfirmType, onDecide } = props;
  const [asking, setAsking] = useState<Decision | null>(null);
  const [reason, setReason] = useState("");
  const id = useId();
  const supported = !result.reasons.includes("UNSUPPORTED_DOCUMENT_TYPE");
  const warnings = result.reasons.filter((code) => !STANDING.includes(code));

  if (pending > 0) {
    return (
      <div className="decide">
        <span role="status">{tr.review.pending(pending)}</span>
        <button type="button" className="primary" disabled={busy} onClick={onSave}>
          {tr.review.save}
        </button>
        <button type="button" disabled={busy} onClick={onDiscard}>
          {tr.review.discard}
        </button>
      </div>
    );
  }
  if (asking === null) {
    return (
      <div className="decide">
        {supported ? (
          <>
            <span role="status">{saved ? tr.review.saved : tr.review.hint}</span>
            <button type="button" className="primary" onClick={() => setAsking("approve")}>
              {tr.review.approve}
            </button>
          </>
        ) : (
          <>
            <span>{tr.review.wrongType}</span>
            <button type="button" className="primary" disabled={busy} onClick={onConfirmType}>
              {tr.review.processAnyway}
            </button>
          </>
        )}
        <button type="button" onClick={() => setAsking("reject")}>
          {tr.review.reject}
        </button>
      </div>
    );
  }

  const approving = asking === "approve";
  function decide(event: FormEvent) {
    event.preventDefault();
    if (asking !== null) onDecide(asking, reason.trim());
  }
  return (
    <form className="decide" onSubmit={decide}>
      {approving && warnings.length > 0 && (
        <div className="warnings">
          <p>{tr.review.openWarnings}</p>
          <ul>
            {warnings.map((code) => (
              <li key={code}>{tr.reason[code]}</li>
            ))}
          </ul>
        </div>
      )}
      <label htmlFor={id}>{approving ? tr.review.approveReason : tr.review.rejectReason}</label>
      <input
        id={id}
        value={reason}
        maxLength={500}
        required={!approving}
        pattern={approving ? undefined : ".*\\S.*"}
        autoComplete="off"
        autoFocus
        onChange={(event) => setReason(event.target.value)}
      />
      <span>{tr.review.final}</span>
      <button type="submit" className="primary" disabled={busy}>
        {!approving
          ? tr.review.reject
          : warnings.length > 0
            ? tr.review.approveAnyway
            : tr.review.approve}
      </button>
      <button type="button" disabled={busy} onClick={() => setAsking(null)}>
        {tr.review.cancel}
      </button>
    </form>
  );
}
