import type { DocumentRecord } from "@/lib/contract";

const WARNING_MS = 7 * 24 * 60 * 60 * 1000;

/** Saklama süresinin dolmasına bir haftadan az kaldı. */
export function expiresSoon({ expires_at }: DocumentRecord): boolean {
  return Date.parse(expires_at) - Date.now() < WARNING_MS;
}
