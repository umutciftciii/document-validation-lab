import { ApiFailure, failureMessage } from "@/lib/api";
import { tr } from "@/messages/tr";

/** Açık oturumda parolayı yeniden soran formların hatası. */
export function explainPassword(error: unknown): string {
  if (!(error instanceof ApiFailure)) return failureMessage(error);
  if (error.code === "FORBIDDEN") return tr.account.wrong;
  if (error.status === 422) return tr.account.invalid;
  if (error.status === 429) return tr.login.tooMany(Math.ceil((error.retryAfter ?? 60) / 60));
  return error.message;
}
