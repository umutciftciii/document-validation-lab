import type { DocumentRecord } from "@/lib/contract";

const WARNING_MS = 7 * 24 * 60 * 60 * 1000;

/** Saklama süresinin dolmasına bir haftadan az kaldıysa silineceği an. Örnek belgenin süresi yoktur. */
export function expiringAt({ expires_at }: DocumentRecord): string | null {
  return expires_at !== null && Date.parse(expires_at) - Date.now() < WARNING_MS ? expires_at : null;
}
