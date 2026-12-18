"""Data behind the interactive browser (`cli-apispec`): find specs in a project,
list endpoints/responses, describe one response in full, and save a new endpoint
drafted in the create wizard. No terminal code here, so all of it is testable."""

import json
import os
import re
import shlex
from typing import Optional

from . import endpoints, schemas
from .mock import sample_from_schema
from .spec import ApidogError, HTTP_METHODS, iter_operations

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build",
              ".next", ".nuxt", "vendor", "coverage", ".cache", ".idea", ".vscode", "target"}
_PREFERRED = re.compile(r"^(openapi|swagger|api|spec)([._-].*)?\.(json|ya?ml)$", re.I)
_MAX_BYTES = 5 * 1024 * 1024


# ── discovery ────────────────────────────────────────────────────────
def _is_openapi3(path: str) -> bool:
    try:
        if os.path.getsize(path) > _MAX_BYTES:
            return False
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return False
    if path.lower().endswith(".json"):
        return re.search(r'"openapi"\s*:\s*"3\.', text) is not None
    return re.search(r"^openapi\s*:\s*['\"]?3\.", text, re.M) is not None


def discover_specs(root: str, max_depth: int = 3) -> list:
    """OpenAPI 3 files under `root`, best guesses first (conventional names, then
    shallower paths). Skips dependency and build folders."""
    found = []
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        depth = os.path.relpath(dirpath, root).count(os.sep) + (dirpath != root)
        dirnames[:] = sorted(d for d in dirnames
                             if d not in _SKIP_DIRS and not d.startswith(".") and depth < max_depth)
        for name in filenames:
            if not name.lower().endswith((".json", ".yaml", ".yml")) or name == "package.json":
                continue
            full = os.path.join(dirpath, name)
            if _is_openapi3(full):
                found.append((0 if _PREFERRED.match(name) else 1, depth, full))
    return [f for _, _, f in sorted(found)]


# ── list screens ─────────────────────────────────────────────────────
def endpoint_rows(spec: dict) -> list:
    """[{'method','path','summary','codes','label'}] in file order."""
    rows = []
    for method, path, op in iter_operations(spec):
        codes = list(op.get("responses", {}))
        rows.append({"method": method, "path": path, "summary": op.get("summary", ""),
                     "codes": codes,
                     "label": f"{method:<6} - {path} [{', '.join(codes)}]"})
    return rows


def response_rows(spec: dict, method: str, path: str) -> list:
    op = endpoints.get(spec, method, path)
    return [{"code": code, "description": r.get("description", ""),
             "label": f"{code} - {r.get('description', '')}"}
            for code, r in op.get("responses", {}).items()]


# ── detail ───────────────────────────────────────────────────────────
def _base_url(spec: dict) -> str:
    servers = spec.get("servers") or []
    url = servers[0].get("url", "") if servers else ""
    for name, var in (servers[0].get("variables", {}) if servers else {}).items():
        url = url.replace("{" + name + "}", str(var.get("default", "")))
    return url.rstrip("/")


def _resolve(spec: dict, node):
    """Follow a local $ref (parameters/responses/requestBodies may be refs)."""
    seen = set()
    while isinstance(node, dict) and "$ref" in node and node["$ref"] not in seen:
        seen.add(node["$ref"])
        target = spec
        for part in node["$ref"].lstrip("#/").split("/"):
            target = target.get(part, {}) if isinstance(target, dict) else {}
        node = target
    return node


def _type_label(spec: dict, schema: dict) -> str:
    if not isinstance(schema, dict):
        return ""
    if "$ref" in schema:
        return schema["$ref"].rsplit("/", 1)[-1]
    if "allOf" in schema and len(schema["allOf"]) == 1:
        return _type_label(spec, schema["allOf"][0])
    if schema.get("type") == "array":
        return f"array<{_type_label(spec, schema.get('items', {})) or 'any'}>"
    label = schema.get("type", "")
    if schema.get("format"):
        label += f" ({schema['format']})"
    return label


def _constraints(schema: dict) -> list:
    out = []
    for key, label in (("enum", "one of"), ("default", "default"), ("minimum", "min"),
                       ("maximum", "max"), ("minLength", "min length"),
                       ("maxLength", "max length"), ("pattern", "pattern")):
        if key in schema:
            val = schema[key]
            out.append(f"{label} {'|'.join(map(str, val)) if key == 'enum' else val}")
    return out


def _param_row(spec: dict, p: dict) -> dict:
    sch = p.get("schema", {})
    return {"name": p.get("name"), "type": _type_label(spec, sch),
            "required": bool(p.get("required")), "description": p.get("description", ""),
            "notes": _constraints(sch),
            "example": p.get("example", sch.get("example", sch.get("default")))}


def _auth_headers(spec: dict, op: dict) -> tuple:
    """Headers/query params implied by `security` (operation level wins)."""
    reqs = op["security"] if "security" in op else spec.get("security", [])
    schemes = spec.get("components", {}).get("securitySchemes", {})
    headers, query = [], []
    for req in reqs or []:
        for name in req:
            s = _resolve(spec, schemes.get(name, {}))
            if s.get("type") == "http" and s.get("scheme", "").lower() == "bearer":
                headers.append({"name": "Authorization", "value": "Bearer <token>", "via": name})
            elif s.get("type") == "http" and s.get("scheme", "").lower() == "basic":
                headers.append({"name": "Authorization", "value": "Basic <base64 user:pass>",
                                "via": name})
            elif s.get("type") == "apiKey" and s.get("in") == "header":
                headers.append({"name": s.get("name", "X-API-Key"), "value": "<api key>", "via": name})
            elif s.get("type") == "apiKey" and s.get("in") == "query":
                query.append({"name": s.get("name", "api_key"), "value": "<api key>", "via": name})
            elif s.get("type") in ("oauth2", "openIdConnect"):
                headers.append({"name": "Authorization", "value": "Bearer <token>", "via": name})
        if headers or query:
            break  # first satisfiable requirement is enough to show
    return headers, query


def _content(spec: dict, content: dict) -> Optional[dict]:
    if not content:
        return None
    ctype = "application/json" if "application/json" in content else next(iter(content))
    media = content[ctype] or {}
    schema = media.get("schema", {})
    if "example" in media:
        sample = media["example"]
    elif media.get("examples"):
        sample = _resolve(spec, next(iter(media["examples"].values()))).get("value")
    else:
        sample = sample_from_schema(spec, schema)
    return {"content_type": ctype, "type": _type_label(spec, schema), "sample": sample}


def detail(spec: dict, method: str, path: str, code: Optional[str] = None) -> dict:
    """Everything needed to call the endpoint and what `code` returns."""
    op = endpoints.get(spec, method, path)
    item = spec["paths"][path]
    params = {}
    for p in item.get("parameters", []) + op.get("parameters", []):  # op-level overrides
        p = _resolve(spec, p)
        if isinstance(p, dict) and p.get("name"):
            params[(p.get("in"), p["name"])] = p
    grouped = {loc: [_param_row(spec, p) for (l, _), p in params.items() if l == loc]
               for loc in ("path", "query", "header", "cookie")}
    auth_headers, auth_query = _auth_headers(spec, op)

    body = None
    rb = _resolve(spec, op.get("requestBody"))
    if isinstance(rb, dict) and rb.get("content"):
        body = _content(spec, rb["content"])
        body["required"] = bool(rb.get("required"))

    response = None
    if code is not None:
        resp = _resolve(spec, op.get("responses", {}).get(code))
        if resp is None:
            raise ApidogError(f"No response {code} on {method.upper()} {path}")
        response = {"code": code, "description": resp.get("description", ""),
                    "body": _content(spec, resp.get("content")),
                    "headers": [{"name": n, "description": _resolve(spec, h).get("description", "")}
                                for n, h in (resp.get("headers") or {}).items()]}

    base = _base_url(spec)
    url = base + path
    query_pairs = [(q["name"], q["example"] if q["example"] is not None else f"<{q['name']}>")
                   for q in grouped["query"] if q["required"]]
    query_pairs += [(q["name"], q["value"]) for q in auth_query]
    full_url = url + ("?" + "&".join(f"{k}={v}" for k, v in query_pairs) if query_pairs else "")

    curl = ["curl", "-X", method.upper(), shlex.quote(full_url or path)]
    for h in auth_headers:
        curl += ["-H", shlex.quote(f"{h['name']}: {h['value']}")]
    for h in grouped["header"]:
        if h["required"]:
            curl += ["-H", shlex.quote(f"{h['name']}: <{h['name']}>")]
    if body:
        curl += ["-H", shlex.quote(f"Content-Type: {body['content_type']}")]
        if body["sample"] is not None and "json" in body["content_type"]:
            curl += ["-d", shlex.quote(json.dumps(body["sample"]))]

    return {"method": method.upper(), "path": path, "summary": op.get("summary", ""),
            "description": op.get("description", ""), "operation_id": op.get("operationId", ""),
            "tags": op.get("tags", []), "deprecated": bool(op.get("deprecated")),
            "base_url": base, "url": url,
            "path_params": grouped["path"], "query_params": grouped["query"],
            "headers": auth_headers + [{"name": h["name"], "value": f"<{h['type'] or 'string'}>",
                                        "required": h["required"],
                                        "description": h["description"]}
                                       for h in grouped["header"]],
            "cookies": grouped["cookie"], "auth_query": auth_query,
            "body": body, "response": response, "curl": " ".join(curl)}


def _param_lines(rows: list) -> list:
    if not rows:
        return ["  -"]
    out = []
    for r in rows:
        bits = [r["type"] or "string", "required" if r["required"] else "optional"] + r["notes"]
        line = f"  {r['name']}  ({', '.join(bits)})"
        if r["description"]:
            line += f"  {r['description']}"
        out.append(line)
    return out


def _json_lines(value) -> list:
    return ["  " + line for line in json.dumps(value, indent=2, ensure_ascii=False).splitlines()]


def render_detail(d: dict) -> str:
    """Plain-text detail page (also what `cli-apispec --list` prints per response)."""
    title = f"{d['method']} {d['path']}"
    if d["response"]:
        title += f"  →  {d['response']['code']} {d['response']['description']}"
    lines = [title, "=" * len(title)]
    if d["summary"]:
        lines.append(d["summary"] + ("  [deprecated]" if d["deprecated"] else ""))
    if d["description"]:
        lines.append(d["description"])
    meta = [f"operationId {d['operation_id']}"] if d["operation_id"] else []
    if d["tags"]:
        meta.append("tags " + ", ".join(d["tags"]))
    if meta:
        lines.append(" · ".join(meta))
    lines += ["", "URL", f"  {d['method']} {d['url'] or d['path']}"]
    if not d["base_url"]:
        lines.append("  (no server set: `cli-anything-apidog -p FILE project set --server URL`)")
    lines += ["", "PATH PARAMS", *_param_lines(d["path_params"])]
    lines += ["", "QUERY PARAMS", *_param_lines(d["query_params"])]
    for q in d["auth_query"]:
        lines.append(f"  {q['name']}={q['value']}  (auth: {q['via']})")
    lines += ["", "REQUEST HEADERS"]
    if d["headers"]:
        for h in d["headers"]:
            extra = f"  (auth: {h['via']})" if "via" in h else \
                f"  ({'required' if h['required'] else 'optional'})" + \
                (f"  {h['description']}" if h.get("description") else "")
            lines.append(f"  {h['name']}: {h['value']}{extra}")
    else:
        lines.append("  -")
    if d["cookies"]:
        lines += ["", "COOKIES", *_param_lines(d["cookies"])]
    lines += ["", "REQUEST BODY"]
    if d["body"]:
        b = d["body"]
        lines.append(f"  {b['content_type']}  {b['type']}  "
                     f"({'required' if b['required'] else 'optional'})")
        if b["sample"] is not None:
            lines += _json_lines(b["sample"])
    else:
        lines.append("  -")
    if d["response"]:
        r = d["response"]
        lines += ["", f"RESPONSE {r['code']}", f"  {r['description']}"]
        for h in r["headers"]:
            lines.append(f"  header {h['name']}" + (f"  {h['description']}" if h["description"] else ""))
        if r["body"]:
            lines.append(f"  {r['body']['content_type']}  {r['body']['type']}")
            if r["body"]["sample"] is not None:
                lines += _json_lines(r["body"]["sample"])
        else:
            lines.append("  (no body)")
    lines += ["", "CURL", "  " + d["curl"]]
    return "\n".join(lines)


def render_list(spec: dict) -> str:
    """Non-interactive overview: endpoints and their responses."""
    out = []
    for row in endpoint_rows(spec):
        out.append(row["label"] + (f"  {row['summary']}" if row["summary"] else ""))
        for r in response_rows(spec, row["method"], row["path"]):
            out.append("    " + r["label"])
    return "\n".join(out) if out else "(no endpoints yet)"


# ── create wizard ────────────────────────────────────────────────────
WIZARD_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
STATUS_TEXT = {
    "200": "OK", "201": "Created", "202": "Accepted", "204": "No Content",
    "400": "Bad Request", "401": "Unauthorized", "403": "Forbidden", "404": "Not Found",
    "409": "Conflict", "422": "Unprocessable Entity", "429": "Too Many Requests",
    "500": "Internal Server Error", "503": "Service Unavailable",
}


def suggest_path(name: str) -> str:
    """'Get products' -> '/products', 'Get product by id' -> '/product/{id}'."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    verbs = {"get", "list", "create", "add", "update", "edit", "delete", "remove", "fetch",
             "show", "find", "search", "all", "new", "a", "an", "the"}
    words = [w for w in words if w not in verbs]
    if "by" in words:
        i = words.index("by")
        base, key = words[:i], words[i + 1:]
        return "/" + "-".join(base or ["items"]) + ("/{" + "_".join(key) + "}" if key else "")
    return "/" + "-".join(words or ["items"])


def suggest_operation_id(spec: dict, name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name) or ["operation"]
    base = words[0].lower() + "".join(w[:1].upper() + w[1:].lower() for w in words[1:])
    used = {op.get("operationId") for _, _, op in iter_operations(spec)}
    candidate, n = base, 2
    while candidate in used:
        candidate, n = f"{base}{n}", n + 1
    return candidate


def default_description(code: str, name: str) -> str:
    if code.startswith("2"):
        return f"success {name.lower()}" if name else STATUS_TEXT.get(code, "Success")
    return STATUS_TEXT.get(code, "Response")


def body_text(schema_name: Optional[str], is_array: bool) -> Optional[str]:
    if not schema_name:
        return None
    return f"array<${schema_name}>" if is_array else schema_name


def apply_draft(spec: dict, draft: dict) -> dict:
    """Write a wizard draft into `spec` (in memory). Draft keys:
    name, method, path, tag, operation_id, description,
    params:   [{name, in, type, required, description}]
    new_schemas: {Name: [{name, type, required}]}
    body:     {schema, array, content_type} or None
    responses: [{code, description, schema, array, content_type}]
    """
    for sname, fields in (draft.get("new_schemas") or {}).items():
        texts = [f"{f['name']}:{f['type']}" + (":required" if f.get("required") else "")
                 for f in fields]
        schemas.add(spec, sname, texts)
    params = []
    for p in draft.get("params", []):
        text = f"{p['name']}:{p['in']}:{p.get('type') or 'string'}"
        if p.get("required"):
            text += ":required"
        if p.get("description"):
            text += f":desc={p['description']}"
        params.append(text)
    op = endpoints.add(spec, draft["method"], draft["path"], summary=draft.get("name", ""),
                       description=draft.get("description", ""),
                       tags=[draft["tag"]] if draft.get("tag") else [],
                       operation_id=draft.get("operation_id", ""), params=params)
    body = draft.get("body")
    if body and body.get("schema"):
        endpoints.set_body(spec, draft["method"], draft["path"],
                           body_text(body["schema"], body.get("array")),
                           body.get("content_type") or "application/json",
                           body.get("required", True))
    responses = {}
    for r in draft.get("responses", []):
        resp = {"description": r.get("description") or default_description(r["code"], "")}
        text = body_text(r.get("schema"), r.get("array"))
        if text:
            ctype = r.get("content_type") or "application/json"
            resp["content"] = {ctype: {"schema": endpoints.content_schema(spec, text)}}
        responses[r["code"]] = resp
    if responses:
        op["responses"] = responses
    return op


def validate_path(path: str, method: str, spec: dict) -> Optional[str]:
    """Error text for the wizard's path prompt, or None when fine."""
    if not path.startswith("/"):
        return "Path must start with /"
    if re.search(r"\s", path):
        return "Path cannot contain spaces"
    if method.lower() in spec.get("paths", {}).get(path, {}):
        return f"{method} {path} already exists"
    if method.lower() not in HTTP_METHODS:
        return f"Unknown method {method}"
    return None
