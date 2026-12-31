import type { ErrorBody } from "@/lib/contract";

/**
 * Tarayıcı API'ye aynı kaynaktan ulaşır: çerez üçüncü tarafa düşmez, CORS açılmaz.
 * Yalnızca aşağıdaki başlıklar geçer. İstemcinin gönderdiği X-Forwarded-For özellikle geçmez;
 * giriş sınırlayıcısı ona güvenseydi sınır aşılabilirdi.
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

export async function forward(request: Request, apiUrl: string): Promise<Response> {
  const { pathname, search } = new URL(request.url);
  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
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
