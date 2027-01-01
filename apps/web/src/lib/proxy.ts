import type { ErrorBody } from "@/lib/contract";

/**
 * Tarayıcı API'ye aynı kaynaktan ulaşır: çerez üçüncü tarafa düşmez, CORS açılmaz.
 * Yalnızca aşağıdaki başlıklar geçer. İstemcinin gönderdiği X-Forwarded-For özellikle geçmez;
 * giriş sınırlayıcısı ona güvenseydi sınır aşılabilirdi. Adres ayrı başlıkta ve anahtarla gider.
 */
const REQUEST_HEADERS = ["accept", "content-type", "cookie", "idempotency-key", "x-csrf-token"];
const RESPONSE_HEADERS = [
  "cache-control",
  "content-type",
  "idempotent-replayed",
  "retry-after",
  "x-content-type-options",
  "x-request-id",
];

export interface Edge {
  /** API ile paylaşılan anahtar. */
  key: string;
  /** Web arayüzünün önündeki vekil sayısı. */
  trustedProxies: number;
}

/**
 * Her vekil kendi gördüğü adresi listenin sonuna ekler; sondan `trustedProxies` kadarı bizimdir,
 * öncesini istemci uydurmuş olabilir. Vekil yoksa liste bütünüyle istemcinindir.
 */
export function clientAddress(forwardedFor: string | null, trustedProxies: number): string | null {
  if (forwardedFor === null || !(trustedProxies > 0)) return null;
  return forwardedFor.split(",").at(-trustedProxies)?.trim() || null;
}

export async function forward(request: Request, apiUrl: string, edge?: Edge): Promise<Response> {
  const { pathname, search } = new URL(request.url);
  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  const address = clientAddress(
    request.headers.get("x-forwarded-for"),
    edge?.trustedProxies ?? 0,
  );
  if (edge?.key && address !== null) {
    headers.set("x-docflow-client-address", address);
    headers.set("x-docflow-web-key", edge.key);
  }
  let response: Response;
  try {
    response = await fetch(new URL(pathname + search, apiUrl), {
      method: request.method,
      headers,
      body: request.body,
      redirect: "manual",
      cache: "no-store",
      signal: request.signal,
      // Yükleme belleğe alınmadan akıtılır.
      ...(request.body === null ? {} : { duplex: "half" }),
    } as RequestInit);
  } catch {
    const body: ErrorBody = {
      code: "SERVICE_UNAVAILABLE",
      message: "Hizmet geçici olarak kullanılamıyor.",
      request_id: "",
    };
    return Response.json(body, { status: 503, headers: { "Cache-Control": "no-store" } });
  }
  const answer = new Headers();
  for (const name of RESPONSE_HEADERS) {
    const value = response.headers.get(name);
    if (value !== null) answer.set(name, value);
  }
  for (const cookie of response.headers.getSetCookie()) answer.append("set-cookie", cookie);
  return new Response(response.body, { status: response.status, headers: answer });
}
