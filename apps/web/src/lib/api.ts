import type {
  ApiKey,
  ApiKeyCreate,
  ApiKeyCreated,
  DocumentAccepted,
  DocumentSchemaDefinition,
  DocumentRecord,
  DocumentStatus,
  ErrorBody,
  ErrorCode,
  ExtractionResult,
  Flow,
  FlowCreate,
  FlowUpdate,
  Invitation,
  InvitationCreate,
  InvitationCreated,
  InvitationInfo,
  Member,
  PasswordChange,
  PasswordResetCreated,
  PasswordResetInfo,
  ReviewChange,
  ReviewRequest,
  Role,
  SchemaExample,
  SchemaVersion,
  Session,
  TenantSettings,
  TotpEnabled,
  TotpSetup,
  TotpStatus,
  Webhook,
  WebhookCreate,
  WebhookCreated,
  WebhookDelivery,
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

/** Bütün sayfalar, en yeni önce. */
async function all<T>(path: string, signal?: AbortSignal): Promise<T[]> {
  const found: T[] = [];
  let cursor: string | null = null;
  do {
    const after: string = cursor === null ? "" : `&cursor=${encodeURIComponent(cursor)}`;
    const page: Page<T> = await request(`${path}?limit=100${after}`, { signal });
    found.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor !== null);
  return found;
}

function post<T>(path: string, body: unknown, csrfToken?: string): Promise<T> {
  const headers = {
    "Content-Type": "application/json",
    ...(csrfToken === undefined ? {} : { "X-CSRF-Token": csrfToken }),
  };
  return request<T>(path, { method: "POST", headers, body: JSON.stringify(body) });
}

export interface Credentials {
  email: string;
  password: string;
  tenant_id?: string;
  code?: string;
}

export const documentPath = (id: string) => `/v1/documents/${encodeURIComponent(id)}`;
const memberPath = (id: string) => `/v1/members/${encodeURIComponent(id)}`;
const webhookPath = (id: string) => `/v1/webhooks/${encodeURIComponent(id)}`;
const examplesPath = (schemaId: string) =>
  `/v1/schemas/${encodeURIComponent(schemaId)}/examples`;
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
  logoutAll: (csrfToken: string) =>
    request<void>("/v1/auth/logout-all", { method: "POST", headers: { "X-CSRF-Token": csrfToken } }),
  changePassword: (change: PasswordChange, csrfToken: string) =>
    post<Session>("/v1/auth/password", change, csrfToken),
  totp: (signal: AbortSignal) => request<TotpStatus>("/v1/auth/totp", { signal }),
  startTotp: (password: string, csrfToken: string) =>
    post<TotpSetup>("/v1/auth/totp", { password }, csrfToken),
  confirmTotp: (code: string, csrfToken: string) =>
    post<TotpEnabled>("/v1/auth/totp/confirm", { code }, csrfToken),
  disableTotp: (password: string, code: string, csrfToken: string) =>
    post<void>("/v1/auth/totp/disable", { password, code }, csrfToken),
  invitation: (token: string) => post<InvitationInfo>("/v1/auth/invitation", { token }),
  acceptInvitation: (token: string, password: string) =>
    post<void>("/v1/auth/invitation/accept", { token, password }),
  passwordReset: (token: string) => post<PasswordResetInfo>("/v1/auth/password-reset", { token }),
  acceptPasswordReset: (token: string, password: string) =>
    post<void>("/v1/auth/password-reset/accept", { token, password }),
  members: (signal: AbortSignal) => all<Member>("/v1/members", signal),
  changeRole: (id: string, role: Role, csrfToken: string) =>
    request<Member>(memberPath(id), {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({ role }),
    }),
  removeMember: (id: string, keepApiKeys: boolean, csrfToken: string) =>
    request<void>(`${memberPath(id)}?keep_api_keys=${keepApiKeys}`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),
  resetTotp: (id: string, csrfToken: string) =>
    request<void>(`${memberPath(id)}/totp`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),
  closeSessions: (id: string, csrfToken: string) =>
    request<void>(`${memberPath(id)}/sessions`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),
  createPasswordReset: (id: string, csrfToken: string) =>
    request<PasswordResetCreated>(`${memberPath(id)}/password-reset`, {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken },
    }),
  invitations: (signal: AbortSignal) => all<Invitation>("/v1/invitations", signal),
  invite: (invitation: InvitationCreate, csrfToken: string) =>
    post<InvitationCreated>("/v1/invitations", invitation, csrfToken),
  revokeInvitation: (id: string, csrfToken: string) =>
    request<void>(`/v1/invitations/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),
  apiKeys: (signal: AbortSignal) => all<ApiKey>("/v1/api-keys", signal),
  createApiKey: (key: ApiKeyCreate, csrfToken: string) =>
    post<ApiKeyCreated>("/v1/api-keys", key, csrfToken),
  revokeApiKey: (id: string, csrfToken: string) =>
    request<void>(`/v1/api-keys/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),
  webhooks: (signal: AbortSignal) => all<Webhook>("/v1/webhooks", signal),
  createWebhook: (webhook: WebhookCreate, csrfToken: string) =>
    post<WebhookCreated>("/v1/webhooks", webhook, csrfToken),
  deleteWebhook: (id: string, csrfToken: string) =>
    request<void>(webhookPath(id), { method: "DELETE", headers: { "X-CSRF-Token": csrfToken } }),
  rotateWebhookSecret: (id: string, keep_previous: boolean, csrfToken: string) =>
    post<WebhookCreated>(`${webhookPath(id)}/secret`, { keep_previous }, csrfToken),
  deliveries: async (id: string, signal: AbortSignal) => {
    const path = `${webhookPath(id)}/deliveries?limit=50`;
    return (await request<Page<WebhookDelivery>>(path, { signal })).items;
  },
  me: (signal: AbortSignal) => request<Session>("/v1/auth/me", { signal }),
  flows: (signal: AbortSignal) => request<Page<Flow>>("/v1/flows?limit=100", { signal }),
  /** Yayımlanmış şema sürümleri, en yeni önce. */
  schemas: async (signal: AbortSignal) => {
    const found = await all<SchemaVersion>("/v1/schemas", signal);
    return found.filter(({ published_at }) => published_at !== null);
  },
  /** Taslak açıp hemen yayımlar; yayımlanan sürüm artık değişmez. */
  createSchema: async (definition: DocumentSchemaDefinition, csrfToken: string) => {
    const draft = await post<SchemaVersion>("/v1/schemas", { definition }, csrfToken);
    return request<SchemaVersion>(`/v1/schemas/${encodeURIComponent(draft.id)}/publish`, {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken },
    });
  },
  /** Türün yeni sürümü. Numara sunucudaki son sürümden sonra gelir; yarım kalmış taslaklar da sayılır. */
  reviseSchema: async (definition: DocumentSchemaDefinition, csrfToken: string) => {
    const versions = (await all<SchemaVersion>("/v1/schemas")).filter(
      (known) => known.definition.name === definition.name,
    );
    const version = Math.max(0, ...versions.map((known) => known.definition.version)) + 1;
    return api.createSchema({ ...definition, version }, csrfToken);
  },
  examples: (schemaId: string, signal: AbortSignal) =>
    all<SchemaExample>(examplesPath(schemaId), signal),
  addExample: (schemaId: string, documentId: string, csrfToken: string) =>
    post<SchemaExample>(examplesPath(schemaId), { document_id: documentId }, csrfToken),
  removeExample: (schemaId: string, id: string, csrfToken: string) =>
    request<void>(`${examplesPath(schemaId)}/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),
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
    query: { status: DocumentStatus | null; flowId: string | null; limit: number; cursor?: string },
    signal?: AbortSignal,
  ) => {
    const search = new URLSearchParams({ limit: String(query.limit) });
    if (query.status) search.set("status", query.status);
    if (query.flowId) search.set("flow_id", query.flowId);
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
