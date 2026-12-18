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


def _body_for(spec: dict, content: dict, smart: bool, seed, example: Optional[str]):
    """Body for one media type: a named example, the example, else a sample/fake value."""
    examples = content.get("examples") or {}
    if example:
        if example not in examples:
            raise ApidogError(f"No example '{example}' (have: {', '.join(examples) or 'none'})")
        return examples[example].get("value")
    if "example" in content:
        return content["example"]
    if smart and content.get("schema"):
        from .fake import Faker, generate
        return generate(spec, content["schema"], Faker(seed))
    if examples:
        return next(iter(examples.values())).get("value")
    return sample_from_schema(spec, content.get("schema", {}))


def respond(spec: dict, method: str, req_path: str, status: Optional[str] = None,
            smart: bool = False, seed=None, example: Optional[str] = None) -> dict:
    """Compute the mock response for a request without any network. smart=True fills
    in realistic fake data (names, emails, dates...) instead of placeholder values."""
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
    content = next((v for k, v in resp.get("content", {}).items() if "json" in k), None)
    body = None
    if content:
        body = _body_for(spec, content, smart, seed, example)
    try:
        status_int = int(code)
    except ValueError:
        status_int = 200
    return {"status": status_int, "body": body, "path": tpl, "params": params}


def make_server(spec: dict, host: str = "127.0.0.1", port: int = 4010, smart: bool = False,
                seed=None, prefix: str = "") -> ThreadingHTTPServer:
    """Headers: X-Mock-Status picks a code, X-Mock-Example a named example,
    X-Mock-Seed fixes the fake data. An unknown example gives a 400."""
    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if self.command == "OPTIONS" and self.headers.get("Access-Control-Request-Method"):
                self.send_response(204)
                self._cors()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            path = self.path
            if prefix and path.startswith(prefix):
                path = path[len(prefix):] or "/"
            try:
                result = respond(spec, self.command, path, self.headers.get("X-Mock-Status"),
                                 smart, self.headers.get("X-Mock-Seed", seed),
                                 self.headers.get("X-Mock-Example"))
            except ApidogError as e:
                result = {"status": 400, "body": {"error": str(e)}}
            payload = b"" if result["body"] is None else json.dumps(result["body"]).encode()
            self.send_response(result["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self._cors()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "*")
            self.send_header("Access-Control-Allow-Headers", "*")

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)
