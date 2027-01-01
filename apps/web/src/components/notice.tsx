import type { ReactNode } from "react";

import { tr } from "@/messages/tr";

interface NoticeProps {
  kind: "error" | "info";
  children: ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
}

export function Notice({ kind, children, onRetry, retryLabel = tr.actions.retry }: NoticeProps) {
  return (
    <div className={`notice ${kind}`} role={kind === "error" ? "alert" : "status"}>
      <div>{children}</div>
      {onRetry && (
        <button type="button" onClick={onRetry}>
          {retryLabel}
        </button>
      )}
    </div>
  );
}
