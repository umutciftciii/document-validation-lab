"""Webhook alıcısı. İstekleri dosyaya yazar; yanıt kodu yolun son parçasıdır (`/500`)."""

import json
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        entry = {"path": self.path, "headers": dict(self.headers), "body": body}
        with open("/tmp/requests", "a", encoding="utf-8") as file:  # noqa: S108
            file.write(json.dumps(entry) + "\n")
        self.send_response(int(self.path.rpartition("/")[2]))
        self.send_header("Content-Length", "0")
        self.end_headers()


if __name__ == "__main__":
    open("/tmp/requests", "w").close()  # noqa: S108
    server = ThreadingHTTPServer(("0.0.0.0", 8443), Handler)  # noqa: S104
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/certs/cert.pem", "/certs/key.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
