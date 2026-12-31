// @vitest-environment node
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

import { afterEach, expect, test } from "vitest";

import { forward } from "./proxy";

let server: Server | undefined;
afterEach(() => server?.close());

async function upstream(handler: (request: IncomingMessage, response: ServerResponse) => void) {
  server = createServer(handler);
  await new Promise<void>((resolve) => server?.listen(0, "127.0.0.1", resolve));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
}

test("yalnızca bilinen başlıklar geçer", async () => {
  let seen: IncomingMessage["headers"] = {};
  const url = await upstream((request, response) => {
    seen = request.headers;
    response.writeHead(200, {
      "Set-Cookie": ["a=1; HttpOnly", "b=2"],
      "Content-Type": "application/json",
      Server: "gizli",
    });
    response.end("{}");
  });
  const response = await forward(
    new Request("http://web/v1/documents?limit=1", {
      headers: { "X-CSRF-Token": "c", "X-Forwarded-For": "1.2.3.4", "X-API-Key": "k", Cookie: "a=1" },
    }),
    url,
  );
  expect(seen).toMatchObject({ "x-csrf-token": "c", cookie: "a=1" });
  expect(seen).not.toHaveProperty("x-forwarded-for");
  expect(seen).not.toHaveProperty("x-api-key");
  expect(response.headers.getSetCookie()).toEqual(["a=1; HttpOnly", "b=2"]);
  expect(response.headers.has("server")).toBe(false);
});

test("gövde, yol ve durum değişmeden geçer", async () => {
  const url = await upstream((request, response) => {
    let size = 0;
    request.on("data", (chunk: Buffer) => (size += chunk.length));
    request.on("end", () => {
      response.writeHead(413);
      response.end(`${request.method} ${request.url} ${size}`);
    });
  });
  const body = new Uint8Array(15 * 1024 * 1024);
  const response = await forward(new Request("http://web/v1/a%2Fb?x=1", { method: "POST", body }), url);
  expect(response.status).toBe(413);
  expect(await response.text()).toBe(`POST /v1/a%2Fb?x=1 ${body.length}`);
});

test("API kapalıysa sözleşmedeki hata döner", async () => {
  const response = await forward(new Request("http://web/v1/flows"), "http://127.0.0.1:1");
  expect(response.status).toBe(503);
  expect(await response.json()).toMatchObject({ code: "SERVICE_UNAVAILABLE" });
});
