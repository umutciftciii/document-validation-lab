import type {
  DocumentAccepted,
  DocumentRecord,
  DocumentStatus,
  ErrorBody,
  ErrorCode,
  ExtractionResult,
  Flow,
  FlowCreate,
  FlowUpdate,
  ReviewChange,
  ReviewRequest,
  SchemaVersion,
  Session,
  TenantSettings,
} from "@/lib/contract";
import { tr } from "@/messages/tr";

interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

/** API'nin döndürdüğü veya ağdan kaynaklanan hata. Sunucu metni değil, `code` karşılığı gösterilir. */
export class ApiFailure extends Error {
  constructor(
    readonly status: number,
    readonly code: ErrorCode,
    readonly details: Record<string, unknown> = {},
    readonly retryAfter: number | null = null,
  ) {
    super(tr.error[code]);
  }
}

export function failureMessage(error: unknown): string {
  return error instanceof ApiFailure ? error.message : tr.error.INTERNAL_ERROR;
}

async function send(path: string, init: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new ApiFailure(0, "SERVICE_UNAVAILABLE");
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as ErrorBody | null;
    const code = body !== null && body.code in tr.error ? body.code : "INTERNAL_ERROR";
    const retryAfter = Number(response.headers.get("Retry-After")) || null;
    throw new ApiFailure(response.status, code, body?.details ?? {}, retryAfter);
  }
  return response;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await send(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export interface Credentials {
  email: string;
  password: string;
  tenant_id?: string;
}

export const documentPath = (id: string) => `/v1/documents/${encodeURIComponent(id)}`;
const reviewPath = (id: string) => `/v1/reviews/${encodeURIComponent(id)}`;
export const pagePath = (id: string, page: number) => `${documentPath(id)}/pages/${page}`;

export const api = {
  login: (credentials: Credentials) =>
    request<Session>("/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(credentials),
    }),
  logout: (csrfToken: string) =>
    request<void>("/v1/auth/logout", { method: "POST", headers: { "X-CSRF-Token": csrfToken } }),
  me: (signal: AbortSignal) => request<Session>("/v1/auth/me", { signal }),
  flows: (signal: AbortSignal) => request<Page<Flow>>("/v1/flows?limit=100", { signal }),
  /** Yayımlanmış şema sürümleri, en yeni önce. */
  schemas: async (signal: AbortSignal) => {
    const found: SchemaVersion[] = [];
    let cursor: string | null = null;
    do {
      const after: string = cursor === null ? "" : `&cursor=${encodeURIComponent(cursor)}`;
      const page: Page<SchemaVersion> = await request(`/v1/schemas?limit=100${after}`, { signal });
      found.push(...page.items);
      cursor = page.next_cursor;
    } while (cursor !== null);
    return found.filter(({ published_at }) => published_at !== null);
  },
  createFlow: (flow: FlowCreate, csrfToken: string) =>
    request<Flow>("/v1/flows", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(flow),
    }),
  updateFlow: (id: string, update: FlowUpdate, csrfToken: string) =>
    request<Flow>(`/v1/flows/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(update),
    }),
  documents: (
    query: { status: DocumentStatus | null; limit: number; cursor?: string },
    signal?: AbortSignal,
  ) => {
    const search = new URLSearchParams({ limit: String(query.limit) });
    if (query.status) search.set("status", query.status);
    if (query.cursor) search.set("cursor", query.cursor);
    return request<Page<DocumentRecord>>(`/v1/documents?${search}`, { signal });
  },
  document: (id: string, signal: AbortSignal) => request<DocumentRecord>(documentPath(id), { signal }),
  result: (id: string, signal: AbortSignal) =>
    request<ExtractionResult>(`${documentPath(id)}/result`, { signal }),
  review: (id: string, body: ReviewRequest, csrfToken: string) =>
    request<ExtractionResult>(reviewPath(id), {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(body),
    }),
  confirmType: (id: string, expected_revision: number, csrfToken: string) =>
    request<DocumentAccepted>(`${reviewPath(id)}/confirm-type`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({ expected_revision }),
    }),
  retry: (id: string, csrfToken: string) =>
    request<DocumentAccepted>(`${documentPath(id)}/retry`, {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken },
    }),
  remove: async (id: string, csrfToken: string) => {
    await send(documentPath(id), { method: "DELETE", headers: { "X-CSRF-Token": csrfToken } });
  },
  changes: (id: string, cursor: string | null, signal?: AbortSignal) =>
    request<Page<ReviewChange>>(
      `${reviewPath(id)}/changes${cursor === null ? "" : `?cursor=${encodeURIComponent(cursor)}`}`,
      { signal },
    ),
  settings: (signal: AbortSignal) => request<TenantSettings>("/v1/tenant/settings", { signal }),
  saveSettings: (settings: TenantSettings, csrfToken: string) =>
    request<TenantSettings>("/v1/tenant/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(settings),
    }),
  upload: (file: File, flowId: string, key: string, csrfToken: string) => {
    const body = new FormData();
    body.set("flow_id", flowId);
    body.set("file", file);
    return request<DocumentAccepted>("/v1/documents", {
      method: "POST",
      headers: { "Idempotency-Key": key, "X-CSRF-Token": csrfToken },
      body,
    });
  },
};
