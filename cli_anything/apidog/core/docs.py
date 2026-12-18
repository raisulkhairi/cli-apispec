"""Browsable API docs: a single HTML file (Scalar, Swagger UI or Redoc from a CDN) and a
local server that also runs the mock, so 'Try it' works without a backend."""

import copy
import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import mock
from .spec import dumps

UIS = ("scalar", "swagger", "redoc")


def open_browser(url: str) -> bool:
    """webbrowser.open, but the launched browser does not inherit our stdout/stderr:
    Chrome logs (e.g. 'ERROR:...zygote... Broken pipe') would otherwise land in the terminal/TUI."""
    import os
    import sys
    import webbrowser
    try:
        sys.stdout.flush()
        sys.stderr.flush()
        saved = os.dup(1), os.dup(2)
    except (OSError, ValueError):
        return webbrowser.open(url)
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
        return webbrowser.open(url)
    finally:
        os.dup2(saved[0], 1)
        os.dup2(saved[1], 2)
        for fd in (devnull, *saved):
            os.close(fd)


def _embed(spec: dict) -> str:
    # JSON is valid JS; escape '<' (no </script>, <!--) and U+2028/9 inside <script>.
    return (json.dumps(spec, ensure_ascii=False).replace("<", "\\u003c")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def render_html(spec: dict, ui: str = "scalar") -> str:
    if ui not in UIS:
        raise ValueError(f"ui must be one of {UIS}")
    title = html.escape(spec.get("info", {}).get("title", "API"))
    data = _embed(spec)
    head = (f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{title}</title>\n")
    if ui == "scalar":
        return (head + "</head>\n<body>\n<div id=\"app\"></div>\n"
                '<script src="https://cdn.jsdelivr.net/npm/@scalar/api-reference"></script>\n'
                f"<script>\nScalar.createApiReference('#app', {{ content: {data}, "
                "showDeveloperTools: 'never', agent: { disabled: true } });\n</script>\n"
                "</body>\n</html>\n")
    if ui == "swagger":
        return (head + '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css">\n'
                "</head>\n<body>\n<div id=\"swagger-ui\"></div>\n"
                '<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>\n'
                f"<script>\nSwaggerUIBundle({{ spec: {data}, dom_id: '#swagger-ui', deepLinking: true }});\n"
                "</script>\n</body>\n</html>\n")
    return (head + "<style>body{margin:0}</style>\n</head>\n<body>\n<div id=\"redoc\"></div>\n"
            '<script src="https://cdn.jsdelivr.net/npm/redoc@2/bundles/redoc.standalone.js"></script>\n'
            f"<script>\nRedoc.init({data}, {{}}, document.getElementById('redoc'));\n</script>\n"
            "</body>\n</html>\n")


def make_server(spec: dict, host: str = "127.0.0.1", port: int = 8080, ui: str = "scalar",
                with_mock: bool = True, smart: bool = True, spec_loader=None):
    """GET / -> docs, /openapi.json|yaml -> spec, /mock/* -> mock responses.
    With with_mock the docs list the mock as the first server, so 'Try it' answers.
    spec_loader (optional) is called on each page load to pick up file edits."""
    mock_prefix = "/mock"
    state = {"spec": spec}

    def current():
        if spec_loader:
            try:
                state["spec"] = spec_loader()
            except Exception:
                pass
        return state["spec"]

    def shown_spec(real_port: int):
        s = copy.deepcopy(current())
        if with_mock:
            url = f"http://{host}:{real_port}{mock_prefix}"
            s["servers"] = [{"url": url, "description": "Local mock (cli-apispec)"}] + \
                [sv for sv in s.get("servers", []) if sv.get("url") != url]
        return s

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, ctype, body: bytes):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _route(self):
            path = self.path.split("?")[0]
            if with_mock and (path == mock_prefix or path.startswith(mock_prefix + "/")):
                return _MockShim(current(), smart, mock_prefix).handle(self)
            if self.command not in ("GET", "HEAD"):
                return self._send(405, "text/plain", b"Method not allowed")
            if path in ("/", "/index.html"):
                return self._send(200, "text/html; charset=utf-8",
                                  render_html(shown_spec(self.server.server_address[1]), ui).encode())
            if path == "/favicon.ico":
                return self._send(204, "image/x-icon", b"")
            if path == "/openapi.json":
                return self._send(200, "application/json", dumps(shown_spec(self.server.server_address[1])).encode())
            if path in ("/openapi.yaml", "/openapi.yml"):
                return self._send(200, "application/yaml", dumps(shown_spec(self.server.server_address[1]), True).encode())
            return self._send(404, "text/plain", b"Not found")

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _route

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


class _MockShim:
    """Run mock.respond for a request already accepted by the docs server."""

    def __init__(self, spec, smart, prefix):
        self.spec, self.smart, self.prefix = spec, smart, prefix

    def handle(self, h):
        length = int(h.headers.get("Content-Length") or 0)
        if length:
            h.rfile.read(length)
        cors = (("Access-Control-Allow-Origin", "*"), ("Access-Control-Allow-Methods", "*"),
                ("Access-Control-Allow-Headers", "*"))
        if h.command == "OPTIONS":
            h.send_response(204)
            for k, v in cors:
                h.send_header(k, v)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        path = h.path[len(self.prefix):] or "/"
        try:
            r = mock.respond(self.spec, h.command, path, h.headers.get("X-Mock-Status"),
                             self.smart, h.headers.get("X-Mock-Seed"), h.headers.get("X-Mock-Example"))
        except Exception as e:  # noqa: BLE001 - report any mock problem to the caller
            r = {"status": 400, "body": {"error": str(e)}}
        body = b"" if r["body"] is None else json.dumps(r["body"]).encode()
        h.send_response(r["status"])
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(body)))
        for k, v in cors:
            h.send_header(k, v)
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(body)


def serve_in_thread(server):
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return t
