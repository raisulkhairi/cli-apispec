"""Local mock: generate sample data from schemas and serve it over localhost."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from .spec import HTTP_METHODS, ApidogError


def _resolve_ref(spec: dict, ref: str) -> dict:
    node = spec
    for part in ref.lstrip("#/").split("/"):
        node = node[part]
    return node


def sample_from_schema(spec: dict, schema: dict, depth: int = 0, _seen=()):
    if not isinstance(schema, dict) or depth > 6:
        return None
    if "$ref" in schema:
        ref = schema["$ref"]
        if ref in _seen:  # recursive schema: stop
            return None
        try:
            return sample_from_schema(spec, _resolve_ref(spec, ref), depth + 1, _seen + (ref,))
        except (KeyError, TypeError):
            return None
    for key in ("example", "default"):
        if key in schema:
            return schema[key]
    if schema.get("enum"):
        return schema["enum"][0]
    for key in ("allOf",):
        if key in schema:
            merged = {}
            for sub in schema[key]:
                part = sample_from_schema(spec, sub, depth + 1, _seen)
                if isinstance(part, dict):
                    merged.update(part)
            return merged
    for key in ("oneOf", "anyOf"):
        if schema.get(key):
            return sample_from_schema(spec, schema[key][0], depth + 1, _seen)
    t = schema.get("type")
    if t is None and "properties" in schema:
        t = "object"
    if t == "object":
        return {k: sample_from_schema(spec, v, depth + 1, _seen)
                for k, v in schema.get("properties", {}).items()}
    if t == "array":
        item = sample_from_schema(spec, schema.get("items", {}), depth + 1, _seen)
        return [] if item is None else [item]
    if t == "integer":
        return 0
    if t == "number":
        return 0.0
    if t == "boolean":
        return True
    if t == "string":
        fmt = schema.get("format")
        return {"date-time": "2025-01-01T00:00:00Z", "date": "2025-01-01", "uuid":
                "00000000-0000-0000-0000-000000000000", "email": "user@example.com"}.get(fmt, "string")
    return None


def _match(spec: dict, method: str, req_path: str):
    """Find (template, operation, path_params); exact paths win over templated ones."""
    m = method.lower()
    best = None
    for tpl, item in spec.get("paths", {}).items():
        if m not in item:
            continue
        names = re.findall(r"\{([^}]+)\}", tpl)
        regex = "^" + re.sub(r"\\\{[^}]+\\\}", "([^/]+)", re.escape(tpl)) + "/?$"
        hit = re.match(regex, req_path)
        if hit:
            score = len(names)
            if best is None or score < best[0]:
                best = (score, tpl, item[m], dict(zip(names, hit.groups())))
    return best[1:] if best else None


def respond(spec: dict, method: str, req_path: str, status: Optional[str] = None) -> dict:
    """Compute the mock response for a request without any network."""
    req_path = req_path.split("?")[0]
    if method.upper() not in [m.upper() for m in HTTP_METHODS]:
        raise ApidogError(f"Invalid method: {method}")
    hit = _match(spec, method, req_path)
    if not hit:
        return {"status": 404, "body": {"error": f"No mock for {method.upper()} {req_path}"}}
    tpl, op, params = hit
    responses = op.get("responses", {})
    code = status or next((c for c in responses if c.startswith("2")), None) or next(iter(responses), "200")
    resp = responses.get(code, {})
    content = resp.get("content", {}).get("application/json")
    body = None
    if content:
        body = content["example"] if "example" in content else \
            sample_from_schema(spec, content.get("schema", {}))
    try:
        status_int = int(code)
    except ValueError:
        status_int = 200
    return {"status": status_int, "body": body, "path": tpl, "params": params}


def make_server(spec: dict, host: str = "127.0.0.1", port: int = 4010) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            result = respond(spec, self.command, self.path, self.headers.get("X-Mock-Status"))
            payload = b"" if result["body"] is None else json.dumps(result["body"]).encode()
            self.send_response(result["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)
