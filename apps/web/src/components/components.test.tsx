// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { DocumentRecord, ExtractionResult, Session } from "@/lib/contract";
import * as navigation from "@/lib/navigation";
import { tr } from "@/messages/tr";

import example from "../../../../packages/contracts/examples/result.needs-review.json";
import nothing from "../../../../packages/contracts/examples/result.nothing-extracted.json";
import { DocumentList, merge } from "./document-list";
import { DocumentView } from "./document-view";
import { LoginForm } from "./login-form";
import { SessionProvider } from "./session";
import { SettingsForm } from "./settings-form";

type Answer = (init: RequestInit | undefined, url: string) => Response;
const json = (body: unknown, status = 200, headers = {}) => Response.json(body, { status, headers });
const error = (status: number, code: string, details = {}, headers = {}) =>
  json({ code, message: "sunucu metni", request_id: "r", details }, status, headers);

const session: Session = {
  user: { id: "u", email: "a@demo.example" },
  tenant: { id: "t", name: "Demo A" },
  role: "owner",
  csrf_token: "belirtec",
  expires_at: "2027-01-01T00:00:00Z",
};
const flow = { id: "f1", name: "Faturalar", status: "active" };

function record(id: string, update: Partial<DocumentRecord> = {}): DocumentRecord {
  return {
    id,
    flow_id: "f1",
    filename: `${id}.pdf`,
    mime_type: "application/pdf",
    byte_size: 10,
    page_count: 2,
    status: "needs_review",
    document_type: "invoice",
    revision: 1,
    latest_job: {
      id: "j",
      attempt: 1,
      status: "succeeded",
      stage: null,
      error_code: null,
      started_at: null,
      finished_at: null,
    },
    created_at: "2026-12-31T10:00:00Z",
    updated_at: "2026-12-31T10:00:00Z",
    expires_at: "2027-01-30T10:00:00Z",
    ...update,
  };
}

let routes: Record<string, Answer>;
let calls: { key: string; init: RequestInit | undefined }[];
beforeEach(() => {
  calls = [];
  routes = {
    "GET /v1/auth/me": () => json(session),
    "GET /v1/flows": () => json({ items: [flow], next_cursor: null }),
    "GET /v1/documents": () => json({ items: [], next_cursor: null }),
  };
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.split("?")[0]}`;
    calls.push({ key, init });
    const answer = routes[key];
    return answer ? Promise.resolve(answer(init, url)) : Promise.reject(new TypeError(`ağ: ${key}`));
  });
});
afterEach(cleanup);

// --- Belge ---

function showDocument(result: unknown = example, update: Partial<DocumentRecord> = {}) {
  routes["GET /v1/documents/d1"] = () => json(record("d1", update));
  routes["GET /v1/documents/d1/result"] = () => json(result);
  render(
    <SessionProvider>
      <DocumentView id="d1" />
    </SessionProvider>,
  );
}

test("alan seçilince kaynağı işaretlenir", async () => {
  const result = structuredClone(example) as unknown as ExtractionResult;
  const total = result.fields.total;
  if (!total?.evidence) throw new Error("örnek değişmiş");
  total.evidence = { source: "ocr", page: 2, bbox: [0.5, 0.25, 0.75, 0.5], excerpt: null };
  showDocument(result);
  const panel = await screen.findByRole("region", { name: tr.document.fields });
  const image = () => screen.getByRole<HTMLImageElement>("img").src;
  expect(image()).toContain("/v1/documents/d1/pages/1");

  const button = within(panel).getByRole("button", { name: /Vergiler dahil toplam/ });
  await userEvent.click(button);
  expect(button.getAttribute("aria-pressed")).toBe("true");
  expect(image()).toContain("/v1/documents/d1/pages/2"); // kaynağın sayfasına geçer
  const marked = document.querySelectorAll<HTMLElement>(".source.selected");
  expect(marked).toHaveLength(1);
  const { left, top, width, height } = marked[0]!.style;
  expect([left, top, width, height]).toEqual(["50%", "25%", "25%", "25%"]);
});

test("belgedeki kutuya basınca alan seçilir", async () => {
  showDocument();
  await screen.findByRole("region", { name: tr.document.fields });
  const box = document.querySelector<HTMLElement>(".source")!;
  await userEvent.click(box);
  expect(box.className).toContain("selected");
  expect(document.querySelectorAll(".panel [aria-pressed=true]")).toHaveLength(1);
});

test("bulunamayan alan boş değil, nedeniyle görünür", async () => {
  showDocument(nothing);
  const panel = await screen.findByRole("region", { name: tr.document.fields });
  expect(within(panel).getAllByText(tr.missing.extraction_failed)).toHaveLength(10);
  expect(within(panel).getByText(tr.reason.MOCK_EXTRACTOR)).toBeTruthy();
  expect(within(panel).getByText(tr.document.noRows)).toBeTruthy();
  expect(document.querySelectorAll(".source")).toHaveLength(0);
});

test("belge metni HTML olarak yorumlanmaz", async () => {
  const result = structuredClone(example) as unknown as ExtractionResult;
  result.fields.supplier_name!.value = "<img src=x onerror=alert(1)>";
  showDocument(result);
  await screen.findByText("<img src=x onerror=alert(1)>");
  expect(screen.getAllByRole("img")).toHaveLength(1);
});

test("işlenemeyen belgenin nedeni görünür, sonucu istenmez", async () => {
  const job = { ...record("d1").latest_job, status: "failed", error_code: "DOCUMENT_ENCRYPTED" } as const;
  showDocument(example, { status: "failed", latest_job: job });
  expect((await screen.findByRole("alert")).textContent).toContain(tr.error.DOCUMENT_ENCRYPTED);
  expect(calls.map(({ key }) => key)).not.toContain("GET /v1/documents/d1/result");
});

test("silinmiş belge için yeniden deneme önerilmez", async () => {
  showDocument();
  routes["GET /v1/documents/d1"] = () => error(410, "DOCUMENT_GONE");
  expect(await screen.findByText(tr.error.DOCUMENT_GONE)).toBeTruthy();
  expect(screen.queryByRole("button", { name: tr.actions.retry })).toBeNull();
});

test("işlenen belge kendiliğinden yenilenir", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    showDocument(example, { status: "processing" });
    await screen.findByText(tr.document.working);
    routes["GET /v1/documents/d1"] = () => json(record("d1"));
    await vi.advanceTimersByTimeAsync(2000);
    expect(await screen.findByRole("region", { name: tr.document.fields })).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

// --- Oturum ---

test("oturum yoksa girişe gidilir", async () => {
  const leave = vi.spyOn(navigation, "goToLogin").mockImplementation(() => undefined);
  routes["GET /v1/auth/me"] = () => error(401, "UNAUTHENTICATED");
  render(<SessionProvider>içerik</SessionProvider>);
  await waitFor(() => expect(leave).toHaveBeenCalled());
  expect(screen.queryByText("içerik")).toBeNull();
});

async function signIn() {
  await userEvent.type(screen.getByLabelText(tr.login.email), "a@demo.example");
  await userEvent.type(screen.getByLabelText(tr.login.password), "parola");
  await userEvent.click(screen.getByRole("button", { name: tr.actions.signIn }));
}

test("giriş hataları anlaşılır", async () => {
  routes["POST /v1/auth/login"] = () => error(401, "UNAUTHENTICATED");
  render(<LoginForm returnTo="/" />);
  await signIn();
  expect((await screen.findByRole("alert")).textContent).toBe(tr.login.wrong);
  routes["POST /v1/auth/login"] = () => error(429, "RATE_LIMITED", {}, { "Retry-After": "850" });
  await userEvent.click(screen.getByRole("button", { name: tr.actions.signIn }));
  expect(await screen.findByText(tr.login.tooMany(15))).toBeTruthy();
});

test("birden çok çalışma alanında seçim istenir", async () => {
  const go = vi.spyOn(navigation, "goTo").mockImplementation(() => undefined);
  const tenants = [
    { id: "t1", name: "Bir" },
    { id: "t2", name: "İki" },
  ];
  routes["POST /v1/auth/login"] = (init) =>
    JSON.parse(String(init?.body)).tenant_id === "t2"
      ? json(session)
      : error(422, "VALIDATION_FAILED", { tenants });
  render(<LoginForm returnTo="/" />);
  await signIn();
  await userEvent.selectOptions(await screen.findByLabelText(tr.login.tenant), "İki");
  await userEvent.click(screen.getByRole("button", { name: tr.actions.signIn }));
  await waitFor(() => expect(go).toHaveBeenCalledWith("/"));
});

// --- Liste ve yükleme ---

function showList() {
  render(
    <SessionProvider>
      <DocumentList />
    </SessionProvider>,
  );
}

const file = (name: string, type = "application/pdf") => new File(["x"], name, { type });

test("yarıda kalan yükleme aynı anahtarla yinelenir", async () => {
  showList();
  await screen.findByText(tr.documents.empty);
  await waitFor(() =>
    expect(screen.getByRole<HTMLButtonElement>("button", { name: tr.upload.choose }).disabled).toBe(false),
  );
  const input = document.querySelector<HTMLInputElement>("input[type=file]")!;
  await userEvent.upload(input, file("fatura.pdf"));
  const retry = await screen.findByRole("button", { name: tr.actions.retry }); // ağ hatası
  routes["POST /v1/documents"] = () => json({ document_id: "d9", job_id: "j", status: "queued" }, 202);
  routes["GET /v1/documents"] = () => json({ items: [record("d9")], next_cursor: null });
  await userEvent.click(retry);
  expect(await screen.findByRole("link", { name: "d9.pdf" })).toBeTruthy();
  expect(await screen.findByText(tr.upload.uploaded(1))).toBeTruthy();
  const headers = calls
    .filter(({ key }) => key === "POST /v1/documents")
    .map(({ init }) => init?.headers as Record<string, string>);
  expect(headers).toHaveLength(2);
  expect(headers[0]!["Idempotency-Key"]).toBe(headers[1]!["Idempotency-Key"]);
  expect(headers[0]!["X-CSRF-Token"]).toBe("belirtec");
});

test("desteklenmeyen dosya gönderilmez", async () => {
  showList();
  await screen.findByText(tr.documents.empty);
  const input = document.querySelector<HTMLInputElement>("input[type=file]")!;
  await userEvent.upload(input, file("not.txt", "text/plain"), { applyAccept: false });
  expect(await screen.findByText(tr.error.DOCUMENT_UNSUPPORTED)).toBeTruthy();
  expect(calls.some(({ key }) => key.startsWith("POST"))).toBe(false);
});

test("izleyici yükleme yapamaz", async () => {
  routes["GET /v1/auth/me"] = () => json({ ...session, role: "viewer" });
  showList();
  await screen.findByText(tr.documents.emptyViewer);
  expect(document.querySelector("input[type=file]")).toBeNull();
});

test("yenileme, sonradan yüklenen eski belgeleri korur", () => {
  const listing = (ids: string[], cursor: string | null) => ({
    status: null,
    items: ids.map((id) => record(id)),
    cursor,
  });
  const ids = (value: ReturnType<typeof merge>) => value.items.map(({ id }) => id);
  const old = listing(["c", "b", "a"], "x");
  expect(ids(merge(listing(["d", "c"], "y"), old))).toEqual(["d", "c", "b", "a"]);
  expect(merge(listing(["d", "c"], "y"), old).cursor).toBe("x");
  expect(ids(merge(listing(["d"], null), old))).toEqual(["d"]);
  expect(ids(merge(listing(["f", "e"], "y"), old))).toEqual(["f", "e"]);
});

// --- Ayarlar ---

function showSettings(role: Session["role"] = "owner") {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  routes["GET /v1/tenant/settings"] = () => json({ tax_ids: ["1234567890"] });
  render(
    <SessionProvider>
      <SettingsForm />
    </SessionProvider>,
  );
}

test("vergi numaraları sadeleştirilip kaydedilir", async () => {
  routes["PUT /v1/tenant/settings"] = (init) => json(JSON.parse(String(init?.body)));
  showSettings();
  const box = await screen.findByLabelText<HTMLTextAreaElement>(tr.settings.taxIds);
  await userEvent.type(box, "\n100 000 001 46\n1234567890\n");
  await userEvent.click(screen.getByRole("button", { name: tr.settings.save }));
  await screen.findByText(tr.settings.saved);
  const sent = calls.find(({ key }) => key === "PUT /v1/tenant/settings")?.init;
  expect(JSON.parse(String(sent?.body))).toEqual({ tax_ids: ["1234567890", "10000000146"] });
  expect(new Headers(sent?.headers).get("X-CSRF-Token")).toBe("belirtec");
  expect(box.value).toBe("1234567890\n10000000146");
});

test("geçersiz numara açıklanır, yazılan silinmez", async () => {
  routes["PUT /v1/tenant/settings"] = () => error(422, "VALIDATION_FAILED");
  showSettings();
  const box = await screen.findByLabelText<HTMLTextAreaElement>(tr.settings.taxIds);
  await userEvent.type(box, "1");
  await userEvent.click(screen.getByRole("button", { name: tr.settings.save }));
  expect((await screen.findByRole("alert")).textContent).toContain(tr.settings.invalid);
  expect(box.value).toBe("12345678901");
});

test("yönetici olmayan ayarı değiştiremez", async () => {
  showSettings("reviewer");
  const box = await screen.findByLabelText<HTMLTextAreaElement>(tr.settings.taxIds);
  expect(box.readOnly).toBe(true);
  expect(screen.queryByRole("button", { name: tr.settings.save })).toBeNull();
});
