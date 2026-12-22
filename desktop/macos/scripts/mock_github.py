"""Nachgestellte GitHub-API für den Ende-zu-Ende-Test des Updaters.

Verhält sich wie GitHub bei einem privaten Repository: ohne Token 404, mit Token die neueste Version;
das Paket wird über die API angefordert und per Umleitung von einem anderen Host ausgeliefert, der –
wie der signierte Speicher von GitHub – Anfragen mit Authorization-Kopf ablehnt.

    python3 mock_github.py --zip Aegis-macOS-arm64.zip --version 0.2.1 --token geheim --port-file p.json --log log.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = "jamiefrenzel05-spec/Aegis"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--port-file", required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--bad-digest", action="store_true")
    args = parser.parse_args()
    archive = Path(args.zip).read_bytes()
    digest = "0" * 64 if args.bad_digest else hashlib.sha256(archive).hexdigest()
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):  # still
            pass

        def record(self, status: int) -> None:
            with lock, open(args.log, "a") as log:
                log.write(json.dumps({"path": self.path, "host": self.headers.get("Host"), "status": status,
                                      "auth": self.headers.get("Authorization"), "accept": self.headers.get("Accept"),
                                      "agent": self.headers.get("User-Agent")}) + "\n")

        def send(self, status: int, body: bytes = b"", kind: str = "application/json", headers: dict | None = None):
            self.record(status)
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def authorized(self) -> bool:
            return self.headers.get("Authorization") == f"Bearer {args.token}"

        def do_GET(self):  # noqa: N802
            port = self.server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            if self.path == f"/repos/{REPO}":
                return self.send(200 if self.authorized() else 404, b"{}")
            if self.path == f"/repos/{REPO}/releases/latest":
                if not self.authorized():
                    return self.send(404, b'{"message":"Not Found"}')
                release = {
                    "tag_name": f"v{args.version}", "name": f"Ægis {args.version}",
                    "body": "## Neu in dieser Version\n- **Testlauf** des Updaters\n- Fehlerbehebungen",
                    "html_url": f"https://github.com/{REPO}/releases/tag/v{args.version}",
                    "published_at": "2026-11-11T12:00:00Z",
                    "assets": [{
                        "name": "Aegis-macOS-arm64.zip", "size": len(archive), "digest": f"sha256:{digest}",
                        "url": f"{base}/repos/{REPO}/releases/assets/7",
                        "browser_download_url": f"{base}/download/Aegis-macOS-arm64.zip",
                    }],
                }
                return self.send(200, json.dumps(release).encode())
            if self.path == f"/repos/{REPO}/releases/assets/7":
                if not self.authorized() or self.headers.get("Accept") != "application/octet-stream":
                    return self.send(404, b'{"message":"Not Found"}')
                # Umleitung auf einen anderen Host (wie GitHub auf seinen Dateispeicher)
                return self.send(302, b"", headers={"Location": f"http://localhost:{port}/signiert/Aegis-macOS-arm64.zip?sig=x"})
            if self.path.startswith("/signiert/"):
                if self.headers.get("Authorization"):
                    return self.send(400, b"Only one auth mechanism allowed", "text/plain")
                return self.send(200, archive, "application/octet-stream")
            return self.send(404, b'{"message":"Not Found"}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Path(args.port_file).write_text(json.dumps({"port": server.server_address[1]}))
    server.serve_forever()


if __name__ == "__main__":
    main()
