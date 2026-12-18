"""Offline conversion: OpenAPI <-> Postman, Markdown docs, curl snippets."""

import json
import re
import shlex
from typing import Optional

from .mock import sample_from_schema
from .spec import ApidogError, iter_operations, new_spec

POSTMAN_SCHEMA = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"


def _base_url(spec: dict, override: Optional[str]) -> str:
    if override:
        return override.rstrip("/")
    servers = spec.get("servers") or []
    return (servers[0].get("url", "") if servers else "http://localhost").rstrip("/")


def _body_sample(spec: dict, op: dict):
    content = op.get("requestBody", {}).get("content", {}).get("application/json")
    if not content:
        return None
    if "example" in content:
        return content["example"]
    return sample_from_schema(spec, content.get("schema", {}))


def _query_params(op: dict):
    return [p for p in op.get("parameters", []) if isinstance(p, dict) and p.get("in") == "query"]


def to_curl(spec: dict, base_url: Optional[str] = None) -> list:
    base, out = _base_url(spec, base_url), []
    for method, path, op in iter_operations(spec):
        url = base + re.sub(r"\{([^}]+)\}", r"<\1>", path)
        required_q = [p for p in _query_params(op) if p.get("required")]
        if required_q:
            url += "?" + "&".join(f"{p['name']}=<{p['name']}>" for p in required_q)
        parts = ["curl", "-X", method, shlex.quote(url)]
        body = _body_sample(spec, op)
        if body is not None:
            parts += ["-H", shlex.quote("Content-Type: application/json"),
                      "-d", shlex.quote(json.dumps(body))]
        out.append({"method": method, "path": path, "command": " ".join(parts)})
    return out


def to_postman(spec: dict, base_url: Optional[str] = None) -> dict:
    base = _base_url(spec, base_url)
    folders: dict = {}
    for method, path, op in iter_operations(spec):
        tag = (op.get("tags") or ["Default"])[0]
        pm_path = re.sub(r"\{([^}]+)\}", r":\1", path)
        segs = [s for s in pm_path.split("/") if s]
        req = {
            "method": method,
            "header": [],
            "url": {
                "raw": "{{baseUrl}}" + pm_path,
                "host": ["{{baseUrl}}"],
                "path": segs,
                "query": [{"key": p["name"], "value": ""} for p in _query_params(op)],
                "variable": [{"key": p["name"], "value": ""} for p in op.get("parameters", [])
                             if isinstance(p, dict) and p.get("in") == "path"],
            },
        }
        if op.get("description"):
            req["description"] = op["description"]
        body = _body_sample(spec, op)
        if body is not None:
            req["header"].append({"key": "Content-Type", "value": "application/json"})
            req["body"] = {"mode": "raw", "raw": json.dumps(body, indent=2),
                           "options": {"raw": {"language": "json"}}}
        folders.setdefault(tag, []).append({
            "name": op.get("summary") or f"{method} {path}", "request": req})
    info = spec.get("info", {})
    return {
        "info": {"name": info.get("title", "API"), "schema": POSTMAN_SCHEMA,
                 "description": info.get("description", "")},
        "item": [{"name": t, "item": items} for t, items in folders.items()],
        "variable": [{"key": "baseUrl", "value": base}],
    }


_SKIP_HEADERS = {"content-type", "authorization", "accept"}
_AUTH_SCHEMES = {
    "bearer": ("bearerAuth", {"type": "http", "scheme": "bearer"}),
    "basic": ("basicAuth", {"type": "http", "scheme": "basic"}),
}


def _auth_scheme(auth):
    """Postman auth object -> (scheme name, securityScheme) or None."""
    if not isinstance(auth, dict):
        return None
    kind = auth.get("type")
    if kind in _AUTH_SCHEMES:
        return _AUTH_SCHEMES[kind]
    if kind == "apikey":
        vals = {v.get("key"): v.get("value") for v in auth.get("apikey", []) if isinstance(v, dict)}
        loc = vals.get("in") or "header"
        return "apiKeyAuth", {"type": "apiKey", "in": loc, "name": vals.get("key") or "X-API-Key"}
    return None


def _json_or_none(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _form_body(fields, mode):
    props = {}
    for f in fields or []:
        if isinstance(f, dict) and f.get("key") and not f.get("disabled"):
            props[f["key"]] = ({"type": "string", "format": "binary"} if f.get("type") == "file"
                               else {"type": "string"})
    ctype = "multipart/form-data" if mode == "formdata" else "application/x-www-form-urlencoded"
    return {"content": {ctype: {"schema": {"type": "object", "properties": props}}}}


def import_postman(collection: dict) -> dict:
    """Postman v2.x collection -> OpenAPI 3: paths, path/query/header params, bodies
    (raw JSON, form-data, urlencoded), saved example responses, auth, baseUrl."""
    if "item" not in collection:
        raise ApidogError("Not a Postman collection (no 'item')")
    info = collection.get("info", {})
    desc = info.get("description", "")
    spec = new_spec(info.get("name", "Imported API"),
                    description=desc if isinstance(desc, str) else "")
    for var in collection.get("variable", []) or []:
        if isinstance(var, dict) and var.get("key") == "baseUrl" and \
                re.match(r"^https?://", str(var.get("value", ""))):
            spec["servers"] = [{"url": var["value"]}]

    def register(auth):
        found = _auth_scheme(auth)
        if not found:
            return None
        name, scheme = found
        spec["components"].setdefault("securitySchemes", {})[name] = scheme
        return name

    top = register(collection.get("auth"))
    if top:
        spec["security"] = [{top: []}]

    def walk(items, tag):
        for it in items:
            if "item" in it:
                walk(it["item"], it.get("name", tag))
                continue
            req = it.get("request")
            if not isinstance(req, dict):
                continue
            method = req.get("method", "GET").lower()
            url = req.get("url", {})
            if isinstance(url, str):
                segs = [s for s in re.sub(r"^[a-z]+://[^/]+", "", url.split("?")[0]).split("/") if s]
                query = []
            else:
                segs = url.get("path", [])
                if isinstance(segs, str):
                    segs = segs.split("/")
                query = url.get("query", []) or []
            path = "/" + "/".join(re.sub(r"^:(.+)$", r"{\1}", str(s)) for s in segs if s)
            op = {"summary": it.get("name", ""), "tags": [tag] if tag else [],
                  "parameters": [], "responses": {}}
            if isinstance(req.get("description"), str) and req["description"]:
                op["description"] = req["description"]
            for name in re.findall(r"\{([^}]+)\}", path):
                op["parameters"].append({"name": name, "in": "path", "required": True,
                                         "schema": {"type": "string"}})
            for q in query:
                if isinstance(q, dict) and q.get("key"):
                    op["parameters"].append({"name": q["key"], "in": "query",
                                             "schema": {"type": "string"}})
            for h in req.get("header", []) or []:
                if isinstance(h, dict) and h.get("key") and not h.get("disabled") \
                        and h["key"].lower() not in _SKIP_HEADERS:
                    op["parameters"].append({"name": h["key"], "in": "header",
                                             "schema": {"type": "string"}})
            body = req.get("body") if isinstance(req.get("body"), dict) else {}
            mode = body.get("mode")
            if mode == "raw":
                example = _json_or_none(body.get("raw"))
                if example is not None:
                    op["requestBody"] = {"content": {"application/json": {"example": example}}}
            elif mode in ("formdata", "urlencoded"):
                op["requestBody"] = _form_body(body.get(mode), mode)
            if "auth" in req:
                name = register(req["auth"])
                if name:
                    op["security"] = [{name: []}]
                elif isinstance(req["auth"], dict) and req["auth"].get("type") == "noauth":
                    op["security"] = []
            for r in it.get("response", []) or []:
                if not isinstance(r, dict):
                    continue
                code = str(r.get("code") or 200)
                resp = op["responses"].setdefault(
                    code, {"description": r.get("status") or r.get("name") or "Response"})
                example = _json_or_none(r.get("body"))
                if example is not None and "content" not in resp:
                    resp["content"] = {"application/json": {"example": example}}
            if not op["responses"]:
                op["responses"]["200"] = {"description": "OK"}
            if not op["parameters"]:
                del op["parameters"]
            if not op["tags"]:
                del op["tags"]
            spec["paths"].setdefault(path, {})[method] = op

    walk(collection["item"], "")
    return spec


def to_markdown(spec: dict) -> str:
    info = spec.get("info", {})
    lines = [f"# {info.get('title', 'API')}", ""]
    if info.get("version"):
        lines += [f"Version: `{info['version']}`", ""]
    if info.get("description"):
        lines += [info["description"], ""]
    for s in spec.get("servers", []):
        lines.append(f"- Server: `{s.get('url')}`")
    if spec.get("servers"):
        lines.append("")
    for method, path, op in iter_operations(spec):
        lines += [f"## {method} {path}", ""]
        if op.get("summary"):
            lines += [f"**{op['summary']}**", ""]
        if op.get("description"):
            lines += [op["description"], ""]
        params = op.get("parameters", [])
        if params:
            lines += ["| Name | In | Type | Required |", "|---|---|---|---|"]
            for p in params:
                lines.append(f"| {p.get('name')} | {p.get('in')} | "
                             f"{p.get('schema', {}).get('type', '')} | {'yes' if p.get('required') else 'no'} |")
            lines.append("")
        body = _body_sample(spec, op)
        if body is not None:
            lines += ["Request body:", "```json", json.dumps(body, indent=2), "```", ""]
        lines += ["Responses:", ""]
        for code, r in op.get("responses", {}).items():
            lines.append(f"- `{code}` {r.get('description', '')}")
        lines.append("")
    schemas = spec.get("components", {}).get("schemas", {})
    if schemas:
        lines += ["## Schemas", ""]
        for name, sch in schemas.items():
            lines += [f"### {name}", "", "```json",
                      json.dumps(sample_from_schema(spec, sch), indent=2), "```", ""]
    return "\n".join(lines)
