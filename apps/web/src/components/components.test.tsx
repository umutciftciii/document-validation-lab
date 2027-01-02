// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { DocumentRecord, ExtractionResult, Role, Session } from "@/lib/contract";
import * as navigation from "@/lib/navigation";
import { fieldLabel } from "@/messages/schema-labels";
import { tr } from "@/messages/tr";

import example from "../../../../packages/contracts/examples/result.needs-review.json";
import nothing from "../../../../packages/contracts/examples/result.nothing-extracted.json";
import { Account } from "./account";
import { ApiKeys } from "./api-keys";
import { DocumentList, merge } from "./document-list";
import { DocumentTypes } from "./document-types";
import { DocumentView } from "./document-view";
import { FlowSettings } from "./flow-settings";
import { LoginForm } from "./login-form";
import { Members } from "./members";
import { FilingProvider } from "./filing";
import { SessionProvider } from "./session";
import { Shell } from "./shell";
import { SettingsForm } from "./settings-form";
import { TeachButton } from "./teach-button";
import { TokenForm } from "./token-form";
import { Webhooks } from "./webhooks";

const push = vi.hoisted(() => vi.fn());
let path = "/";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }), usePathname: () => path }));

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
    expires_at: "2099-01-30T10:00:00Z",
    ...update,
  };
}

let routes: Record<string, Answer>;
let calls: { key: string; url: string; init: RequestInit | undefined }[];
beforeEach(() => {
  calls = [];
  push.mockReset();
  path = "/";
  routes = {
    "GET /v1/auth/me": () => json(session),
    "GET /v1/flows": () => json({ items: [flow], next_cursor: null }),
    "GET /v1/documents": () => json({ items: [], next_cursor: null }),
    "GET /v1/auth/totp": () => json({ enabled_at: null, recovery_codes_left: 0 }),
  };
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.split("?")[0]}`;
    calls.push({ key, init, url });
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

test("XML dosyasında görüntü yerine alanın dosyadaki yeri gösterilir", async () => {
  const result = structuredClone(example) as unknown as ExtractionResult;
  const excerpt = "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount: 120.00";
  result.fields.total!.evidence = { source: "structured", page: null, bbox: null, excerpt };
  showDocument(result, { mime_type: "application/xml", page_count: null });
  const viewer = await screen.findByRole("region", { name: tr.document.xml });
  expect(within(viewer).getByText(tr.document.xmlSelect)).toBeTruthy();
  expect(screen.queryByRole("img")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: /Vergiler dahil toplam/ }));
  expect(within(viewer).getByText(excerpt)).toBeTruthy();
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
  expect(screen.queryByRole("button", { name: tr.actions.retry })).toBeNull(); // aynı hata çıkar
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

// --- Düzeltme ve karar ---

const sent = () => {
  const call = calls.filter(({ key }) => key.startsWith("PATCH")).at(-1);
  return JSON.parse(String(call?.init?.body));
};
const answerReview = (update: object) => {
  routes["PATCH /v1/reviews/d1"] = () => json({ ...example, ...update });
};
const press = async (name: string) =>
  userEvent.click(await screen.findByRole("button", { name }));
const selectTotal = async () => {
  await screen.findByRole("region", { name: tr.document.fields });
  await userEvent.click(document.querySelector('.panel [data-path="total"]')!);
};
const fillTotal = async (value: string) => {
  await selectTotal();
  const box = screen.getByLabelText<HTMLInputElement>(tr.review.newValue("Vergiler dahil toplam"));
  await userEvent.clear(box);
  if (value !== "") await userEvent.type(box, value);
  return box;
};

test("düzeltme sözleşmedeki biçimde kaydedilir", async () => {
  showDocument();
  answerReview({ revision: 2 });
  await fillTotal("1.250,5");
  expect(screen.getByText(tr.review.edited)).toBeTruthy();
  expect(screen.queryByRole("button", { name: tr.review.approve })).toBeNull();
  await press(tr.review.save);
  expect(await screen.findByText(tr.review.saved)).toBeTruthy();
  expect(sent()).toEqual({
    action: "save",
    expected_revision: example.revision,
    changes: [{ path: "total", value: "1250.5" }],
  });
  expect(screen.getByText(tr.document.revision(2))).toBeTruthy();
});

test("biçimi hatalı değer gönderilmez", async () => {
  showDocument();
  const box = await fillTotal("bin");
  await press(tr.review.save);
  expect(screen.getByRole("alert").textContent).toBe(tr.review.wrongFormat.decimal);
  expect(box.getAttribute("aria-invalid")).toBe("true");
  expect(calls.some(({ key }) => key.startsWith("PATCH"))).toBe(false);
});

test("uyarısı kalan belge ancak ikinci adımda onaylanır", async () => {
  showDocument({ ...example, reasons: ["REVIEW_REQUIRED_BY_POLICY", "TOTAL_MISMATCH"] });
  answerReview({ status: "approved", verified: true, verified_at: "2027-01-01T10:00:00Z" });
  await press(tr.review.approve);
  expect(calls.some(({ key }) => key.startsWith("PATCH"))).toBe(false);
  expect(screen.getAllByText(tr.reason.TOTAL_MISMATCH).length).toBeGreaterThan(1);
  await press(tr.review.approveAnyway);
  expect(await screen.findByText(/^Onaylandı: /)).toBeTruthy();
  expect(sent()).toEqual({ action: "approve", expected_revision: example.revision });
  expect(screen.queryByRole("button", { name: tr.review.reject })).toBeNull();
});

test("ret nedeni zorunludur", async () => {
  showDocument();
  answerReview({ status: "rejected", decision_reason: "bize ait değil" });
  await press(tr.review.reject);
  await press(tr.review.reject);
  expect(calls.some(({ key }) => key.startsWith("PATCH"))).toBe(false);
  await userEvent.type(screen.getByLabelText(tr.review.rejectReason), "bize ait değil");
  await press(tr.review.reject);
  expect(await screen.findByText("bize ait değil")).toBeTruthy();
  expect(sent().reason).toBe("bize ait değil");
});

test("başka tür sayılan belge yine de işletilir", async () => {
  const reasons = ["REVIEW_REQUIRED_BY_POLICY", "UNSUPPORTED_DOCUMENT_TYPE"];
  showDocument({ ...example, document_type: "other", fields: {}, tables: {}, reasons });
  const button = await screen.findByRole("button", { name: tr.review.processAnyway });
  expect(screen.queryByRole("button", { name: tr.review.approve })).toBeNull();
  routes["POST /v1/reviews/d1/confirm-type"] = () => {
    routes["GET /v1/documents/d1"] = () => json(record("d1", { status: "queued" }));
    return json({ document_id: "d1", job_id: "j2", status: "queued" }, 202);
  };
  await userEvent.click(button);
  expect(await screen.findByText(tr.document.working)).toBeTruthy();
  const call = calls.find(({ key }) => key === "POST /v1/reviews/d1/confirm-type");
  expect(JSON.parse(String(call?.init?.body))).toEqual({ expected_revision: example.revision });
});

test("işlenemeyen belge yeniden denenir", async () => {
  const job = { ...record("d1").latest_job, status: "failed", error_code: "SERVICE_UNAVAILABLE" } as const;
  showDocument(example, { status: "failed", latest_job: job });
  const button = await screen.findByRole("button", { name: tr.actions.retry });
  routes["POST /v1/documents/d1/retry"] = () => error(409, "INVALID_STATE");
  await userEvent.click(button);
  expect(await screen.findByText(tr.error.INVALID_STATE)).toBeTruthy();
  routes["POST /v1/documents/d1/retry"] = () => {
    routes["GET /v1/documents/d1"] = () => json(record("d1", { status: "queued" }));
    return json({ document_id: "d1", job_id: "j2", status: "queued" }, 202);
  };
  await press(tr.actions.retry);
  expect(await screen.findByText(tr.document.working)).toBeTruthy();
});

test("belge bu arada değiştiyse yazılan korunur ve son hâli yüklenebilir", async () => {
  showDocument();
  routes["PATCH /v1/reviews/d1"] = () => error(409, "REVISION_CONFLICT");
  const box = await fillTotal("5,00");
  await press(tr.review.save);
  expect(await screen.findByText(tr.review.conflict)).toBeTruthy();
  expect(box.value).toBe("5,00");
  routes["GET /v1/documents/d1/result"] = () => json({ ...example, revision: 7 });
  await press(tr.review.reload);
  expect(await screen.findByText(tr.document.revision(7))).toBeTruthy();
  expect(screen.queryByText(tr.review.edited)).toBeNull();
});

test("satırı olmayan tabloya satır eklenir", async () => {
  showDocument(nothing);
  await press(tr.review.addRow);
  const cell = document.querySelector<HTMLElement>('[data-path="line_items[0].line_total"]')!;
  await userEvent.click(cell);
  await userEvent.type(screen.getByLabelText(tr.review.newValue("Tutar, 1. satır")), "10,00");
  routes["PATCH /v1/reviews/d1"] = () => json({ ...nothing, revision: 2 });
  await press(tr.review.save);
  await screen.findByText(tr.review.saved);
  expect(sent().changes).toEqual([{ path: "line_items[0].line_total", value: "10.00" }]);
});

test("kaydedilmemiş değişiklikle ayrılırken sorulur", async () => {
  const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
  showDocument();
  await fillTotal("5,00");
  const link = screen.getByRole("link", { name: new RegExp(tr.actions.backToList) });
  const event = new MouseEvent("click", { bubbles: true, cancelable: true });
  link.dispatchEvent(event);
  expect(ask).toHaveBeenCalledWith(tr.review.leave);
  expect(event.defaultPrevented).toBe(true);
});

test.each(["viewer", "developer"] as const)("%s düzeltemez ve karar veremez", async (role) => {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  showDocument();
  await selectTotal();
  expect(screen.queryByRole("textbox")).toBeNull();
  for (const name of [tr.review.approve, tr.review.reject, tr.review.addRow]) {
    expect(screen.queryByRole("button", { name })).toBeNull();
  }
});

test("geçmiş açılınca yüklenir", async () => {
  const change = {
    id: "c1",
    revision: 2,
    path: "total",
    old_value: "1200.00",
    new_value: null,
    actor_type: "user",
    actor_id: "u",
    reason: "okunmuyor",
    created_at: "2027-01-01T10:00:00Z",
  };
  routes["GET /v1/reviews/d1/changes"] = () => json({ items: [change], next_cursor: null });
  showDocument({ ...example, document_id: "d1", revision: 2 });
  await screen.findByText(tr.review.history);
  expect(calls.some(({ key }) => key.endsWith("/changes"))).toBe(false);
  await userEvent.click(screen.getByText(tr.review.history));
  const item = (await screen.findByText("1.200,00", { selector: "del" })).closest("li")!;
  expect(item.textContent).toContain(tr.review.empty);
  expect(item.textContent).toContain(tr.review.you);
  expect(item.textContent).toContain("okunmuyor");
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

test("e-Fatura XML'i gönderilir", async () => {
  showList();
  await screen.findByText(tr.documents.empty);
  const input = document.querySelector<HTMLInputElement>("input[type=file]")!;
  await userEvent.upload(input, file("fatura.xml", "text/xml"));
  await waitFor(() => expect(calls.some(({ key }) => key === "POST /v1/documents")).toBe(true));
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

function showShell(role: Session["role"] = "owner") {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  render(
    <SessionProvider>
      <FilingProvider>
        <Shell>{path === "/" && <DocumentList />}</Shell>
      </FilingProvider>
    </SessionProvider>,
  );
}

test("dosya sekmesi listeyi süzer ve yükleme o dosyaya gider", async () => {
  const urls: string[] = [];
  routes["GET /v1/flows"] = () =>
    json({ items: [{ ...flow, id: "f2", name: "İrsaliyeler" }, flow], next_cursor: null });
  routes["GET /v1/documents"] = (_, url) => {
    urls.push(url);
    return json({ items: [], next_cursor: null });
  };
  showShell();
  const tabs = within(await screen.findByRole("navigation", { name: tr.shell.folders }));
  const tab = await tabs.findByRole("link", { name: "İrsaliyeler" });
  await screen.findByText(tr.documents.empty);
  expect(screen.getByRole("combobox", { name: tr.upload.flow })).toBeTruthy();
  fireEvent.click(tab);
  expect(await screen.findByRole("heading", { name: "İrsaliyeler" })).toBeTruthy();
  await screen.findByText(tr.documents.emptyFilter);
  expect(urls.at(-1)).toContain("flow_id=f2");
  expect(tab.getAttribute("aria-current")).toBe("true");
  expect(screen.queryByRole("combobox", { name: tr.upload.flow })).toBeNull();

  let sent: FormDataEntryValue | null = null;
  routes["POST /v1/documents"] = (init) => {
    sent = (init?.body as FormData).get("flow_id");
    return json({ document_id: "d9", job_id: "j", status: "queued" }, 202);
  };
  const input = document.querySelector<HTMLInputElement>("input[type=file]")!;
  await userEvent.upload(input, file("irsaliye.pdf"));
  await screen.findByText(tr.upload.uploaded(1));
  expect(sent).toBe("f2");
});

test("ayar bölümleri role göre görünür", async () => {
  path = "/hesap";
  showShell("reviewer");
  const sections = within(await screen.findByRole("navigation", { name: tr.shell.sections }));
  expect(sections.getAllByRole("link").map(({ textContent }) => textContent)).toEqual([
    tr.settings.section,
    tr.account.title,
  ]);
  expect(sections.getByRole("link", { current: "page" }).textContent).toBe(tr.account.title);
});

test("yenileme, sonradan yüklenen eski belgeleri korur", () => {
  const listing = (ids: string[], cursor: string | null) => ({
    status: null,
    flowId: null,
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
  routes["GET /v1/tenant/settings"] = () => json({ tax_ids: ["1234567890"], retention_days: 30 });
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
  const days = screen.getByLabelText(tr.settings.retention);
  await userEvent.clear(days);
  await userEvent.type(days, "90");
  await userEvent.click(screen.getByRole("button", { name: tr.settings.save }));
  await screen.findByText(tr.settings.saved);
  const sent = calls.find(({ key }) => key === "PUT /v1/tenant/settings")?.init;
  expect(JSON.parse(String(sent?.body))).toEqual({
    tax_ids: ["1234567890", "10000000146"],
    retention_days: 90,
  });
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
  expect(screen.getByLabelText<HTMLInputElement>(tr.settings.retention).readOnly).toBe(true);
  expect(screen.queryByRole("button", { name: tr.settings.save })).toBeNull();
});

// --- Silme ---

test("belge ancak onaydan sonra silinir ve listeye dönülür", async () => {
  routes["DELETE /v1/documents/d1"] = () => new Response(null, { status: 202 });
  showDocument();
  await userEvent.click(await screen.findByRole("button", { name: tr.deletion.start }));
  await userEvent.click(screen.getByRole("button", { name: tr.deletion.cancel }));
  await userEvent.click(screen.getByRole("button", { name: tr.deletion.start }));
  expect(calls.some(({ key }) => key.startsWith("DELETE"))).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: tr.deletion.confirm }));
  await waitFor(() => expect(push).toHaveBeenCalledWith("/"));
  const sent = calls.find(({ key }) => key === "DELETE /v1/documents/d1")?.init;
  expect(new Headers(sent?.headers).get("X-CSRF-Token")).toBe("belirtec");
});

test("silinemeyen belgenin nedeni görünür, zaten silinmişse listeye dönülür", async () => {
  routes["DELETE /v1/documents/d1"] = () => error(503, "SERVICE_UNAVAILABLE");
  showDocument();
  await userEvent.click(await screen.findByRole("button", { name: tr.deletion.start }));
  await userEvent.click(screen.getByRole("button", { name: tr.deletion.confirm }));
  expect((await screen.findByRole("alert")).textContent).toContain(tr.error.SERVICE_UNAVAILABLE);
  expect(push).not.toHaveBeenCalled();
  routes["DELETE /v1/documents/d1"] = () => error(410, "DOCUMENT_GONE");
  await userEvent.click(screen.getByRole("button", { name: tr.deletion.confirm }));
  await waitFor(() => expect(push).toHaveBeenCalledWith("/"));
});

test.each(["reviewer", "developer", "viewer"] as const)("%s belge silemez", async (role) => {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  showDocument();
  await screen.findByRole("heading", { name: "d1.pdf" });
  expect(screen.queryByRole("button", { name: tr.deletion.start })).toBeNull();
});

test.each([
  [6, true],
  [8, false],
])("saklama süresinin bitmesine %i gün kala uyarı: %s", async (days, warned) => {
  const expires_at = new Date(Date.now() + days * 86_400_000).toISOString();
  showDocument(example, { expires_at });
  await screen.findByRole("heading", { name: "d1.pdf" });
  expect(screen.queryByText(/Saklama süresi doluyor/) !== null).toBe(warned);
});

test("örnek belgenin süresi yoktur, uyarı görünmez", async () => {
  showDocument(example, { expires_at: null });
  await screen.findByRole("heading", { name: "d1.pdf" });
  expect(screen.queryByText(/Saklama süresi doluyor/)).toBeNull();
});

// --- Flow ayarları ---

const invoiceSchema = (id: string, version: number, published_at: string | null) => ({
  id,
  definition: { name: "invoice", version, document_type: "invoice", fields: [], tables: [], rules: [] },
  published_at,
  created_at: "2027-01-01T00:00:00Z",
});
const stored = { ...flow, active_schema_version_id: "s1", retention_days: null };

function showFlows(role: Session["role"] = "owner") {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  routes["GET /v1/flows"] = () => json({ items: [stored], next_cursor: null });
  routes["GET /v1/schemas"] = (_, url) =>
    url.includes("cursor=")
      ? json({ items: [invoiceSchema("s1", 1, "2027-01-01T00:00:00Z")], next_cursor: null })
      : json({
          items: [invoiceSchema("s3", 3, null), invoiceSchema("s2", 2, "2027-01-01T00:00:00Z")],
          next_cursor: "sonra",
        });
  render(
    <SessionProvider>
      <FlowSettings />
    </SessionProvider>,
  );
}

const body = (key: string) =>
  JSON.parse(String(calls.filter((call) => call.key === key).at(-1)?.init?.body)) as unknown;

test("Flow eklenir; taslak şema seçilemez", async () => {
  showFlows();
  await press(tr.flows.add);
  const schema = screen.getByLabelText<HTMLSelectElement>(tr.flows.schema);
  expect([...schema.options].map(({ value }) => value)).toEqual(["s2", "s1"]);
  await userEvent.type(screen.getByLabelText(tr.flows.name), " Masraflar ");
  routes["POST /v1/flows"] = () => error(422, "VALIDATION_FAILED");
  await userEvent.type(screen.getByLabelText(tr.flows.retention), "90");
  await press(tr.flows.create);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.flows.invalid);
  routes["POST /v1/flows"] = (init) =>
    json({ ...stored, id: "f2", retention_days: null, ...JSON.parse(String(init?.body)) }, 201);
  await userEvent.clear(screen.getByLabelText(tr.flows.retention));
  await press(tr.flows.create);
  expect(await screen.findByText(tr.flows.saved("Masraflar"))).toBeTruthy();
  expect(body("POST /v1/flows")).toEqual({ name: "Masraflar", active_schema_version_id: "s2" });
  expect(screen.getByRole("row", { name: /Masraflar.*sürüm 2/ })).toBeTruthy();
});

test("Flow düzenlenir ve arşivlenir", async () => {
  showFlows();
  routes["PATCH /v1/flows/f1"] = (init) => json({ ...stored, ...JSON.parse(String(init?.body)) });
  await press(tr.flows.editOf("Faturalar"));
  await userEvent.type(screen.getByLabelText(tr.flows.retention), "10");
  await press(tr.flows.save);
  expect(await screen.findByRole("row", { name: /Faturalar.*10 gün/ })).toBeTruthy();
  expect(body("PATCH /v1/flows/f1")).toEqual({
    name: "Faturalar",
    active_schema_version_id: "s1",
    retention_days: 10,
  });
  await press(tr.flows.archiveOf("Faturalar"));
  expect(await screen.findByText(tr.flows.archived)).toBeTruthy();
  expect(body("PATCH /v1/flows/f1")).toEqual({ status: "archived" });
  expect(screen.getByRole("button", { name: tr.flows.activateOf("Faturalar") })).toBeTruthy();
});

test("yönetici olmayan Flow'ları yalnızca görür", async () => {
  showFlows("reviewer");
  expect(await screen.findByRole("row", { name: /Faturalar/ })).toBeTruthy();
  expect(screen.queryAllByRole("button", { name: /Flow|Düzenle|Arşivle/ })).toHaveLength(0);
});

// --- Üyeler, hesap ve tek kullanımlık bağlantılar ---

const people = (["owner", "reviewer"] as const).map((role, index) => ({
  id: index === 0 ? "u" : "u2",
  email: index === 0 ? "a@demo.example" : "b@demo.example",
  role,
  totp_enabled: index === 1,
  api_keys: index === 0 ? [] : ["Muhasebe", "Arşiv"],
  created_at: "2027-01-01T00:00:00Z",
}));
const pending = {
  id: "i1",
  email: "c@demo.example",
  role: "viewer",
  created_at: "2027-01-01T00:00:00Z",
  expires_at: "2027-01-04T00:00:00Z",
};

function showMembers(role: Session["role"] = "owner") {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  routes["GET /v1/members"] = () => json({ items: people, next_cursor: null });
  routes["GET /v1/invitations"] = () => json({ items: [pending], next_cursor: null });
  render(
    <SessionProvider>
      <Members />
    </SessionProvider>,
  );
}

const removals = () =>
  calls.filter(({ key }) => key.startsWith("DELETE")).map(({ url }) => url.slice(url.indexOf("/v1")));

test("davet bağlantısı belirteci adresin # sonrasında taşır", async () => {
  showMembers();
  await userEvent.type(await screen.findByLabelText(tr.members.email), "yeni@demo.example");
  await userEvent.selectOptions(screen.getByLabelText(tr.members.role), "admin");
  routes["POST /v1/invitations"] = () => error(409, "INVALID_STATE");
  await press(tr.members.createLink);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.members.notInvited);
  routes["POST /v1/invitations"] = () =>
    json({ invitation: { ...pending, email: "yeni@demo.example" }, token: "gizli" }, 201);
  await press(tr.members.createLink);
  const link = await screen.findByLabelText<HTMLInputElement>(
    tr.members.invitationLink("yeni@demo.example"),
  );
  expect(link.value).toBe(`${window.location.origin}/davet#gizli`);
  expect(body("POST /v1/invitations")).toEqual({ email: "yeni@demo.example", role: "admin" });
});

test("üye ancak onaydan sonra çıkarılır; kişi kendi satırında işlem görmez", async () => {
  showMembers();
  expect(await screen.findByRole("row", { name: /a@demo.example.*Siz/ })).toBeTruthy();
  expect(screen.queryByRole("button", { name: tr.members.removeOf("a@demo.example") })).toBeNull();
  await press(tr.members.removeOf("b@demo.example"));
  expect(screen.getByText(/Muhasebe, Arşiv/)).toBeTruthy();
  expect(calls.some(({ key }) => key.startsWith("DELETE"))).toBe(false);
  routes["DELETE /v1/members/u2"] = () => new Response(null, { status: 204 });
  await press(tr.members.removeConfirm);
  expect(await screen.findByText(tr.members.removed("b@demo.example"))).toBeTruthy();
  expect(removals()).toEqual(["/v1/members/u2?keep_api_keys=false"]);
});

test("çıkarılanın anahtarları yalnızca işaret kaldırılırsa açık kalır", async () => {
  showMembers();
  routes["DELETE /v1/members/u2"] = () => new Response(null, { status: 204 });
  await press(tr.members.removeOf("b@demo.example"));
  await userEvent.click(screen.getByRole("checkbox", { name: tr.members.revokeKeys(2) }));
  // Vazgeçip yeniden açınca seçim güvenli hâline döner.
  await press(tr.members.cancel);
  await press(tr.members.removeOf("b@demo.example"));
  const choice = screen.getByRole<HTMLInputElement>("checkbox", { name: tr.members.revokeKeys(2) });
  expect(choice.checked).toBe(true);
  await userEvent.click(choice);
  await press(tr.members.removeConfirm);
  expect(await screen.findByText(tr.members.removed("b@demo.example"))).toBeTruthy();
  expect(removals()).toEqual(["/v1/members/u2?keep_api_keys=true"]);
});

test("üyenin iki adımlı girişi onaydan sonra kapatılır", async () => {
  showMembers();
  expect(await screen.findByRole("row", { name: /a@demo.example.*Siz/ })).toBeTruthy();
  expect(screen.getAllByText(tr.members.twoStep)).toHaveLength(1);
  await press(tr.members.resetTwoStepOf("b@demo.example"));
  expect(screen.getByText(/kurtarma kodlarını kaybettiğinden/)).toBeTruthy();
  routes["DELETE /v1/members/u2/totp"] = () => error(409, "INVALID_STATE");
  await press(tr.members.resetTwoStep);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.members.twoStepShared);
  await press(tr.members.resetTwoStepOf("b@demo.example"));
  routes["DELETE /v1/members/u2/totp"] = () => new Response(null, { status: 204 });
  await press(tr.members.resetTwoStep);
  expect(await screen.findByText(tr.members.twoStepReset("b@demo.example"))).toBeTruthy();
});

test("rol kaydedilene kadar değişmez; paylaşılan hesabın parolası sıfırlanamaz", async () => {
  showMembers();
  const role = await screen.findByLabelText(tr.members.roleOf("b@demo.example"));
  await userEvent.selectOptions(role, "developer");
  expect(calls.some(({ key }) => key.startsWith("PATCH"))).toBe(false);
  routes["PATCH /v1/members/u2"] = () => json({ ...people[1], role: "developer" });
  await press(tr.members.saveRoleOf("b@demo.example"));
  expect(await screen.findByText(tr.members.roleSaved("b@demo.example"))).toBeTruthy();
  expect(body("PATCH /v1/members/u2")).toEqual({ role: "developer" });
  routes["POST /v1/members/u2/password-reset"] = () => error(409, "INVALID_STATE");
  await press(tr.members.resetOf("b@demo.example"));
  expect((await screen.findByRole("alert")).textContent).toContain(tr.members.shared);
});

test("yönetici sahibe dokunamaz ve sahip rolü veremez", async () => {
  showMembers("admin");
  const roles = await screen.findByLabelText<HTMLSelectElement>(tr.members.role);
  expect([...roles.options].map(({ value }) => value)).not.toContain("owner");
  expect(screen.queryByLabelText(tr.members.roleOf("a@demo.example"))).toBeNull();
});

test("yönetici olmayana üyeler sorulmaz", async () => {
  showMembers("viewer");
  expect(await screen.findByText(tr.members.readOnly)).toBeTruthy();
  expect(calls.some(({ key }) => key === "GET /v1/members")).toBe(false);
  expect(screen.queryByRole("link", { name: tr.members.title })).toBeNull();
});

// --- API anahtarları ---

const apiKey = (id: string, update = {}) => ({
  id,
  name: `Anahtar ${id}`,
  prefix: `dfk_${id}`,
  scopes: ["documents:read"],
  created_by: "a@demo.example",
  created_at: "2027-01-01T00:00:00Z",
  expires_at: null,
  revoked_at: null,
  last_used_at: null,
  ...update,
});

function showKeys(role: Session["role"] = "owner") {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  routes["GET /v1/api-keys"] = () =>
    json({
      items: [
        apiKey("k1"),
        apiKey("k2", { expires_at: "2020-01-01T00:00:00Z" }),
        apiKey("k3", { revoked_at: "2027-01-01T00:00:00Z", created_by: null }),
      ],
      next_cursor: null,
    });
  render(
    <SessionProvider>
      <ApiKeys />
    </SessionProvider>,
  );
}

test("anahtar seçilen izinlerle açılır ve gizli değeri bir kez görünür", async () => {
  showKeys();
  await userEvent.type(await screen.findByLabelText(tr.apiKeys.name), " Muhasebe ");
  await userEvent.click(screen.getByLabelText(tr.scope["documents:write"]));
  await userEvent.selectOptions(screen.getByLabelText(tr.apiKeys.lifetime), tr.apiKeys.unlimited);
  routes["POST /v1/api-keys"] = () =>
    json({ api_key: apiKey("k4", { name: "Muhasebe" }), secret: "dfk_k4.gizli" }, 201);
  await press(tr.apiKeys.create);
  const secret = await screen.findByLabelText<HTMLInputElement>(tr.apiKeys.secretOf("Muhasebe"));
  expect(secret.value).toBe("dfk_k4.gizli");
  expect(body("POST /v1/api-keys")).toEqual({
    name: "Muhasebe",
    scopes: ["documents:read", "results:read", "flows:read"],
    expires_at: null,
  });
  await press(tr.apiKeys.revokeOf("Anahtar k1"));
  routes["DELETE /v1/api-keys/k1"] = () => new Response(null, { status: 204 });
  expect(calls.some(({ key }) => key.startsWith("DELETE"))).toBe(false);
  await press(tr.apiKeys.revokeConfirm);
  expect(await screen.findByText(tr.apiKeys.revoked("Anahtar k1"))).toBeTruthy();
  expect(screen.queryByDisplayValue("dfk_k4.gizli")).toBeNull();
});

test("süresi dolan ve iptal edilen anahtar ayrı durur, iptal edilemez", async () => {
  showKeys();
  expect(await screen.findByText(tr.apiKeys.closed(2))).toBeTruthy();
  expect(screen.getByRole("button", { name: tr.apiKeys.revokeOf("Anahtar k1") })).toBeTruthy();
  for (const id of ["k2", "k3"])
    expect(screen.queryByRole("button", { name: tr.apiKeys.revokeOf(`Anahtar ${id}`) })).toBeNull();
});

test("geliştirici anahtarları göremez", async () => {
  showKeys("developer");
  expect(await screen.findByText(tr.apiKeys.readOnly)).toBeTruthy();
  expect(calls.some(({ key }) => key === "GET /v1/api-keys")).toBe(false);
});

// --- Webhook'lar ---

const hook = {
  id: "w1",
  url: "https://alici.example/olay",
  subscribed_events: ["document.approved"],
  enabled: true,
  previous_secret_expires_at: null,
  created_at: "2027-01-01T00:00:00Z",
};
const delivery = (id: string, update: object) => ({
  id,
  event_id: "e1",
  document_id: "d1",
  event_type: "document.approved",
  attempt: 1,
  status: "delivered",
  http_status: null,
  error: null,
  next_retry_at: null,
  created_at: "2027-01-01T00:00:00Z",
  ...update,
});

function showWebhooks(role: Session["role"] = "developer") {
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  routes["GET /v1/webhooks"] = () => json({ items: [hook], next_cursor: null });
  render(
    <SessionProvider>
      <Webhooks />
    </SessionProvider>,
  );
}

test("hedef seçilen olaylarla eklenir, imza anahtarı bir kez görünür", async () => {
  showWebhooks();
  const url = "https://yeni.example/olay";
  await userEvent.type(await screen.findByLabelText(tr.webhooks.url), url);
  await userEvent.click(screen.getByLabelText(tr.webhookEvent["document.failed"]));
  routes["POST /v1/webhooks"] = () => error(409, "INVALID_STATE");
  await press(tr.webhooks.create);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.webhooks.full);
  routes["POST /v1/webhooks"] = () =>
    json({ webhook: { ...hook, id: "w2", url }, secret: "whsec_gizli" }, 201);
  await press(tr.webhooks.create);
  const secret = await screen.findByLabelText<HTMLInputElement>(tr.webhooks.secretOf(url));
  expect(secret.value).toBe("whsec_gizli");
  expect(body("POST /v1/webhooks")).toEqual({
    url,
    subscribed_events: ["document.needs_review", "document.approved", "document.rejected"],
  });
});

test("teslimatlar nedeniyle gösterilir; hedef onaydan sonra kaldırılır", async () => {
  showWebhooks();
  routes["GET /v1/webhooks/w1/deliveries"] = () =>
    json({
      items: [
        delivery("t3", { status: "pending", attempt: 3, next_retry_at: "2027-01-01T00:05:00Z" }),
        delivery("t2", { status: "failed", attempt: 2, error: "timeout" }),
        delivery("t1", { status: "failed", http_status: 503 }),
      ],
      next_cursor: "daha",
    });
  await press(tr.webhooks.deliveriesOf(hook.url));
  expect(await screen.findByText(tr.deliveryError.timeout)).toBeTruthy();
  expect(screen.getByText(tr.webhooks.answered(503))).toBeTruthy();
  expect(screen.getByText(/^En erken/)).toBeTruthy();
  const links = screen.getAllByRole("link", { name: tr.webhookEvent["document.approved"] });
  expect(links[0]?.getAttribute("href")).toBe("/belgeler/d1");
  await press(tr.webhooks.removeOf(hook.url));
  expect(calls.some(({ key }) => key.startsWith("DELETE"))).toBe(false);
  routes["DELETE /v1/webhooks/w1"] = () => new Response(null, { status: 204 });
  await press(tr.webhooks.removeConfirm);
  expect(await screen.findByText(tr.webhooks.removed(hook.url))).toBeTruthy();
});

test("imza anahtarı yenilenir; sızan anahtar hemen bırakılabilir", async () => {
  showWebhooks();
  const renewed = { ...hook, previous_secret_expires_at: "2099-01-02T00:00:00Z" };
  routes["POST /v1/webhooks/w1/secret"] = () => json({ webhook: renewed, secret: "whsec_yeni" }, 201);
  await press(tr.webhooks.rotateOf(hook.url));
  expect(calls.some(({ key }) => key.startsWith("POST"))).toBe(false);
  routes["GET /v1/webhooks"] = () => json({ items: [renewed], next_cursor: null });
  await press(tr.webhooks.rotateConfirm);
  const shown = await screen.findByLabelText<HTMLInputElement>(tr.webhooks.secretOf(hook.url));
  expect(shown.value).toBe("whsec_yeni");
  expect(body("POST /v1/webhooks/w1/secret")).toEqual({ keep_previous: true });
  expect(await screen.findByText(/^Eski anahtar .* kadar geçerli$/)).toBeTruthy();
  await press(tr.webhooks.rotateOf(hook.url));
  await userEvent.click(screen.getByRole("checkbox", { name: tr.webhooks.keepPrevious }));
  await press(tr.webhooks.rotateConfirm);
  await screen.findByLabelText(tr.webhooks.secretOf(hook.url));
  expect(body("POST /v1/webhooks/w1/secret")).toEqual({ keep_previous: false });
});

test("inceleyen webhook'ları göremez", async () => {
  showWebhooks("reviewer");
  expect(await screen.findByText(tr.webhooks.readOnly)).toBeTruthy();
  expect(calls.some(({ key }) => key === "GET /v1/webhooks")).toBe(false);
  expect(screen.queryByRole("link", { name: tr.webhooks.title })).toBeNull();
});

test("parola değişince sonraki istek yeni CSRF belirtecini taşır", async () => {
  render(
    <SessionProvider>
      <Account />
    </SessionProvider>,
  );
  await userEvent.type(await screen.findByLabelText(tr.account.current), "eski-parolam");
  await userEvent.type(screen.getByLabelText(tr.account.next), "yepyeni-parolam");
  routes["POST /v1/auth/password"] = () => error(403, "FORBIDDEN");
  await press(tr.account.change);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.account.wrong);
  routes["POST /v1/auth/password"] = () => json({ ...session, csrf_token: "yeni" });
  await press(tr.account.change);
  expect(await screen.findByText(tr.account.changed)).toBeTruthy();
  const goTo = vi.spyOn(navigation, "goTo").mockImplementation(() => undefined);
  routes["POST /v1/auth/logout-all"] = () => new Response(null, { status: 204 });
  await press(tr.account.closeAll);
  await waitFor(() => expect(goTo).toHaveBeenCalledWith("/giris"));
  expect(new Headers(calls.at(-1)?.init?.headers).get("X-CSRF-Token")).toBe("yeni");
});

test("iki adımlı giriş kodla açılır, kurtarma kodları bir kez görünür, parolayla kapanır", async () => {
  const off = { enabled_at: null, recovery_codes_left: 0 };
  routes["GET /v1/auth/totp"] = () => json(off);
  render(
    <SessionProvider>
      <Account />
    </SessionProvider>,
  );
  await userEvent.type(await screen.findByLabelText(tr.account.yourPassword), "parolam");
  routes["POST /v1/auth/totp"] = () =>
    json({ secret: "GEZDGNBV", uri: "otpauth://totp/x?secret=GEZDGNBV" }, 201);
  await press(tr.account.twoStepStart);
  expect(await screen.findByRole("img", { name: tr.account.qr })).toBeTruthy();
  expect(screen.getByLabelText<HTMLInputElement>(tr.account.twoStepManual).value).toBe("GEZDGNBV");

  await userEvent.type(screen.getByLabelText(tr.account.twoStepCode), "123456");
  routes["POST /v1/auth/totp/confirm"] = () => error(403, "TOTP_INVALID");
  await press(tr.account.twoStepConfirm);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.login.wrongCode);
  routes["POST /v1/auth/totp/confirm"] = () =>
    json({ session: { ...session, csrf_token: "yeni" }, recovery_codes: ["abcd-efgh", "ijkl-mnop"] });
  routes["GET /v1/auth/totp"] = () =>
    json({ enabled_at: "2027-01-02T10:00:00Z", recovery_codes_left: 2 });
  await press(tr.account.twoStepConfirm);
  expect(await screen.findByText("ijkl-mnop")).toBeTruthy();
  await press(tr.account.saved);
  expect(screen.queryByText("ijkl-mnop")).toBeNull();
  expect(await screen.findByText(tr.account.fewCodes)).toBeTruthy();

  await press(tr.account.twoStepClose);
  await userEvent.type(screen.getByLabelText(tr.account.yourPassword), "parolam");
  await userEvent.type(screen.getByLabelText(tr.account.anyCode), "abcd-efgh");
  routes["POST /v1/auth/totp/disable"] = () => new Response(null, { status: 204 });
  routes["GET /v1/auth/totp"] = () => json(off);
  await press(tr.account.twoStepClose);
  expect(await screen.findByText(tr.account.twoStepClosed)).toBeTruthy();
  expect(body("POST /v1/auth/totp/disable")).toEqual({ password: "parolam", code: "abcd-efgh" });
  const sent = calls.filter(({ key }) => key === "POST /v1/auth/totp/disable").at(-1);
  expect(new Headers(sent?.init?.headers).get("X-CSRF-Token")).toBe("yeni");
});

test("girişte kod yalnızca istenince sorulur", async () => {
  const goTo = vi.spyOn(navigation, "goTo").mockImplementation(() => undefined);
  render(<LoginForm returnTo="/" />);
  await userEvent.type(screen.getByLabelText(tr.login.email), "a@demo.example");
  await userEvent.type(screen.getByLabelText(tr.login.password), "parolam");
  expect(screen.queryByLabelText(tr.login.code)).toBeNull();
  routes["POST /v1/auth/login"] = () => error(401, "TOTP_REQUIRED");
  await press(tr.actions.signIn);
  const code = await screen.findByLabelText(tr.login.code);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(document.activeElement).toBe(code);
  await userEvent.type(code, "123456");
  routes["POST /v1/auth/login"] = () => error(401, "TOTP_INVALID");
  await press(tr.actions.signIn);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.login.wrongCode);
  routes["POST /v1/auth/login"] = () => json(session);
  await press(tr.actions.signIn);
  await waitFor(() => expect(goTo).toHaveBeenCalledWith("/"));
  expect(body("POST /v1/auth/login")).toEqual({
    email: "a@demo.example",
    password: "parolam",
    code: "123456",
  });
});

test("belirteç adresten silinir ve gövdede gönderilir", async () => {
  window.history.replaceState(null, "", "/davet#gizli");
  routes["POST /v1/auth/invitation"] = () =>
    json({ email: "c@demo.example", role: "viewer", tenant_name: "Demo A" });
  render(<TokenForm kind="invitation" />);
  await userEvent.type(await screen.findByLabelText(tr.login.password), "uzun-bir-parola");
  expect(window.location.hash).toBe("");
  routes["POST /v1/auth/invitation/accept"] = () => error(401, "UNAUTHENTICATED");
  await press(tr.link.accept);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.link.wrong);
  routes["POST /v1/auth/invitation/accept"] = () => new Response(null, { status: 204 });
  await press(tr.link.accept);
  expect(await screen.findByText(tr.link.joined)).toBeTruthy();
  expect(body("POST /v1/auth/invitation/accept")).toEqual({
    token: "gizli",
    password: "uzun-bir-parola",
  });
});

test("geçersiz veya belirteçsiz bağlantı açıklanır", async () => {
  window.history.replaceState(null, "", "/parola");
  render(<TokenForm kind="reset" />);
  expect((await screen.findByRole("alert")).textContent).toContain(tr.link.unusable);
  expect(calls).toEqual([]);
});

// --- Belge türleri ---

const schemaVersion = {
  id: "s1",
  definition: {
    name: "basvuru",
    version: 1,
    document_type: "basvuru",
    description: "Başvuru formu",
    fields: [{ name: "ad", type: "string", required: true, description: "Adı soyadı" }],
    tables: [],
    rules: [],
  },
  published_at: "2027-01-02T00:00:00Z",
  created_at: "2027-01-02T00:00:00Z",
};
const taught = {
  id: "o1",
  schema_version_id: "s1",
  document_id: "d1",
  filename: "ornek.pdf",
  created_at: "2027-01-02T00:00:00Z",
};
const typeFlow = { ...flow, name: "Başvuru formu", active_schema_version_id: "s1" };

function showTypes(role: Role = "owner", examples: unknown[] = []) {
  path = "/turler";
  routes["GET /v1/auth/me"] = () => json({ ...session, role });
  routes["GET /v1/flows"] = () => json({ items: [typeFlow], next_cursor: null });
  routes["GET /v1/schemas"] = () => json({ items: [schemaVersion], next_cursor: null });
  routes["GET /v1/schemas/s1/examples"] = () => json({ items: examples, next_cursor: null });
  render(
    <SessionProvider>
      <FilingProvider>
        <DocumentTypes />
      </FilingProvider>
    </SessionProvider>,
  );
}

test("belge türü görünen adlarıyla oluşturulur ve dosyası açılır", async () => {
  showTypes();
  const sent: unknown[] = [];
  routes["POST /v1/schemas"] = (init) => {
    sent.push(JSON.parse(init?.body as string));
    return json({ ...schemaVersion, id: "s2" }, 201);
  };
  routes["POST /v1/schemas/s2/publish"] = () => json({ ...schemaVersion, id: "s2" });
  routes["POST /v1/flows"] = (init) => {
    sent.push(JSON.parse(init?.body as string));
    return json({ ...flow, id: "f2" }, 201);
  };
  await userEvent.click(await screen.findByRole("button", { name: tr.types.add }));
  await userEvent.type(screen.getByLabelText(tr.types.name), "Uçuş evrakı");
  await userEvent.type(screen.getByLabelText(tr.types.field(1)), "Uçuş no");
  await userEvent.type(screen.getByLabelText(tr.types.field(2)), "Uçuş  No");
  await userEvent.click(screen.getByRole("button", { name: tr.types.removeField(3) }));
  await userEvent.click(screen.getByRole("button", { name: tr.types.create }));
  expect(screen.getByRole("alert").textContent).toBe(tr.types.repeated);
  expect(sent).toEqual([]);

  await userEvent.clear(screen.getByLabelText(tr.types.field(2)));
  await userEvent.type(screen.getByLabelText(tr.types.field(2)), "Kalkış");
  await userEvent.selectOptions(screen.getByLabelText(tr.types.kind(2)), "date");
  await userEvent.click(screen.getByLabelText(tr.types.requiredOf(2)));
  await userEvent.click(screen.getByRole("button", { name: tr.types.create }));
  await screen.findByText(tr.types.created("Uçuş evrakı"));
  const field = (name: string, type: string, required: boolean, description: string) => ({
    name,
    type,
    required,
    description,
  });
  expect(sent).toEqual([
    {
      definition: {
        name: "ucus_evraki",
        version: 1,
        document_type: "ucus_evraki",
        description: "Uçuş evrakı",
        fields: [
          field("ucus_no", "string", false, "Uçuş no"),
          field("kalkis", "date", true, "Kalkış"),
        ],
        tables: [],
        rules: [],
      },
    },
    { name: "Uçuş evrakı", active_schema_version_id: "s2" },
  ]);
});

test("türe alan eklenir, dosya yeni sürüme geçer", async () => {
  showTypes();
  const sent: [string, unknown][] = [];
  routes["POST /v1/schemas"] = (init) => {
    sent.push(["schema", JSON.parse(init?.body as string)]);
    return json({ ...schemaVersion, id: "s2" }, 201);
  };
  routes["POST /v1/schemas/s2/publish"] = () => json({ ...schemaVersion, id: "s2" });
  routes[`PATCH /v1/flows/${flow.id}`] = (init) => {
    sent.push(["flow", JSON.parse(init?.body as string)]);
    return json(typeFlow);
  };
  const edit = { name: tr.types.editOf("Başvuru formu") };
  await userEvent.click(await screen.findByRole("button", edit));
  await userEvent.click(screen.getByRole("button", { name: tr.types.addField }));
  await userEvent.type(screen.getByLabelText(tr.types.field(2)), "Şube");
  await userEvent.click(screen.getByRole("button", { name: tr.types.save }));
  await screen.findByText(tr.types.saved("Başvuru formu"));
  const added = { name: "sube", type: "string", required: false, description: "Şube" };
  const { definition } = schemaVersion;
  expect(sent).toEqual([
    ["schema", { definition: { ...definition, version: 2, fields: [...definition.fields, added] } }],
    ["flow", { name: "Başvuru formu", active_schema_version_id: "s2" }],
  ]);

  sent.length = 0;
  await userEvent.click(await screen.findByRole("button", edit));
  await userEvent.click(screen.getByRole("button", { name: tr.types.save }));
  await screen.findByText(tr.types.saved("Başvuru formu"));
  expect(sent).toEqual([["flow", { name: "Başvuru formu", active_schema_version_id: "s1" }]]);
});

test("tür dosyası örneklerini gösterir ve yönetici kaldırabilir", async () => {
  showTypes("owner", [taught]);
  routes["DELETE /v1/schemas/s1/examples/o1"] = () => new Response(null, { status: 204 });
  expect(await screen.findByText("ornek.pdf")).toBeTruthy();
  expect(screen.getByText(/1 örnek/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: tr.types.removeOf("ornek.pdf"), hidden: true }));
  expect(screen.getByText(tr.types.removeWarning("ornek.pdf"))).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: tr.types.cancel }));
  expect(screen.getByText(/1 örnek/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: tr.types.removeOf("ornek.pdf"), hidden: true }));
  await userEvent.click(screen.getByRole("button", { name: tr.types.remove }));
  expect(await screen.findByText(/Henüz örnek yok/)).toBeTruthy();
});

test("yönetici olmayan türleri görür, değiştiremez", async () => {
  showTypes("viewer", [taught]);
  expect(await screen.findByText("ornek.pdf")).toBeTruthy();
  expect(screen.queryByRole("button", { hidden: true })).toBeNull();
});

test("onaylı belge örnek yapılır", async () => {
  routes["GET /v1/schemas"] = () => json({ items: [schemaVersion], next_cursor: null });
  routes["GET /v1/schemas/s1/examples"] = () => json({ items: [], next_cursor: null });
  routes["POST /v1/schemas/s1/examples"] = () => error(409, "INVALID_STATE");
  render(
    <SessionProvider>
      <FilingProvider>
        <TeachButton documentId="d1" schema={{ name: "basvuru", version: 1, columns: {} }} />
      </FilingProvider>
    </SessionProvider>,
  );
  const button = await screen.findByRole("button", { name: tr.types.teach });
  await userEvent.click(button);
  expect((await screen.findByRole("alert")).textContent).toBe(tr.types.refused);
  routes["POST /v1/schemas/s1/examples"] = () => json(taught, 201);
  await userEvent.click(button);
  expect(await screen.findByText(tr.types.taught)).toBeTruthy();
  expect(screen.queryByRole("button", { name: tr.types.teach })).toBeNull();
  expect(fieldLabel("basvuru", "ad")).toBe("Adı soyadı");
});
