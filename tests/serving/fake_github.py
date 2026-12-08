"""A local HTTP server that imitates the GitHub release asset endpoints (used by the downloader tests and the budgets).

Endpoints, as on api.github.com:
    GET /repos/{owner}/{repo}/releases/tags/{tag}   -> release JSON with assets (id, name, size, url); needs the token
    GET /repos/{owner}/{repo}/releases/assets/{id}  -> 302 to the storage host (here: "localhost" instead of "127.0.0.1")
    GET /download/{name}                             -> the bytes; refuses requests that still carry the Authorization
                                                        header (as the real storage does); supports Range
Fault modes: interrupt (the first transfer of each asset stops half way), corrupt (wrong bytes).
throttle: seconds to sleep between 64 KiB blocks of a download, so concurrent downloads overlap (race tests).
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import threading
import time


class FakeGitHub:
    def __init__(self, files: dict, token="test-token-123", repo="owner/repo", tag="v1", mode=None, throttle=None):
        self.files = {name: Path(path) for name, path in files.items()}
        self.token, self.repo, self.tag, self.mode, self.throttle = token, repo, tag, mode, throttle
        self.requests = []
        self.interrupted = set()
        self.auth_leaks = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def api(self):
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, code, body=b"", headers=None):
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                auth = self.headers.get("Authorization")
                fake.requests.append({"path": self.path, "auth": auth is not None, "range": self.headers.get("Range")})
                names = list(fake.files)
                release = re.fullmatch(rf"/repos/{re.escape(fake.repo)}/releases/tags/{re.escape(fake.tag)}", self.path)
                asset = re.fullmatch(rf"/repos/{re.escape(fake.repo)}/releases/assets/(\d+)", self.path)
                if release or asset:
                    if auth != f"Bearer {fake.token}":
                        return self._send(404, b'{"message": "Not Found"}')
                if release:
                    assets = [{"id": i + 1, "name": n, "size": fake.files[n].stat().st_size,
                               "url": f"{fake.api}/repos/{fake.repo}/releases/assets/{i + 1}"} for i, n in enumerate(names)]
                    return self._send(200, json.dumps({"tag_name": fake.tag, "assets": assets}).encode(), {"Content-Type": "application/json"})
                if asset:
                    index = int(asset.group(1)) - 1
                    if not 0 <= index < len(names):
                        return self._send(404)
                    location = f"http://localhost:{fake.port}/download/{names[index]}"
                    return self._send(302, b"", {"Location": location})
                download = re.fullmatch(r"/download/(.+)", self.path)
                if download:
                    if auth is not None:
                        fake.auth_leaks += 1
                        return self._send(400, b"Only one auth mechanism allowed")
                    name = download.group(1)
                    if name not in fake.files:
                        return self._send(404)
                    data = fake.files[name].read_bytes()
                    if fake.mode == "corrupt" and not name.endswith(".json"):
                        data = bytes(reversed(data))
                    start = 0
                    match = re.fullmatch(r"bytes=(\d+)-", self.headers.get("Range") or "")
                    if match:
                        start = int(match.group(1))
                    body = data[start:]
                    if fake.mode == "interrupt" and name not in fake.interrupted and not name.endswith(".json") and len(body) > 10:
                        fake.interrupted.add(name)
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body[: len(body) // 2])
                        self.wfile.flush()
                        self.close_connection = True
                        return
                    code = 206 if match else 200
                    headers = {"Content-Type": "application/octet-stream"}
                    if match:
                        headers["Content-Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
                    if fake.throttle and not name.endswith(".json"):
                        self.send_response(code)
                        for k, v in headers.items():
                            self.send_header(k, v)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        for offset in range(0, len(body), 1 << 16):
                            self.wfile.write(body[offset:offset + (1 << 16)])
                            self.wfile.flush()
                            time.sleep(fake.throttle)
                        return
                    return self._send(code, body, headers)
                return self._send(404)

        return Handler
