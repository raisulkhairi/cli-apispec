"""Import from cURL commands, HAR captures, Swagger 2.0 and URLs; merge into a project."""

import copy
import json
import re
import shlex
import urllib.parse
import urllib.request
from collections import Counter
from typing import Optional

from .spec import ApidogError, HTTP_METHODS, new_spec

_SKIP_HEADERS = {"content-type", "accept", "user-agent", "content-length", "host", "connection",
                 "accept-encoding", "accept-language", "origin", "referer", "cookie", "pragma",
                 "cache-control", "authorization", "x-api-key", "api-key"}


# ── schema inference from example values ────────────────────────────
def infer_schema(value, depth: int = 0) -> dict:
    if depth > 12:
        return {}
    if value is None:
        return {"nullable": True}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        sch = {"type": "string"}
        for fmt, rx in (("date-time", r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}.*"), ("date", r"\d{4}-\d{2}-\d{2}"),
                        ("email", r"[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}"),
                        ("uuid", r"[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"),
                        ("uri", r"https?://\S+")):
            if re.fullmatch(rx, value):
                sch["format"] = fmt
                break
        return sch
    if isinstance(value, list):
        items = {}
        for v in value[:20]:
            s = infer_schema(v, depth + 1)
            if not items:
                items = s
            elif isinstance(v, dict) and items.get("type") == "object":
                for k, ps in s.get("properties", {}).items():
                    items["properties"].setdefault(k, ps)
        return {"type": "array", "items": items}
    if isinstance(value, dict):
        return {"type": "object",
                "properties": {k: infer_schema(v, depth + 1) for k, v in value.items()}}
    return {}


def _json(text):
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


# ── path templating for concrete URLs ────────────────────────────────
_ID = re.compile(r"\d+|[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}|[0-9a-fA-F]{24}")


def template_path(path: str) -> tuple:
    """'/users/12/posts/9' -> ('/users/{userId}/posts/{postId}', {'userId': '12', ...})."""
    segs, out, values = [s for s in path.split("/") if s], [], {}
    for i, seg in enumerate(segs):
        seg = urllib.parse.unquote(seg)
        if _ID.fullmatch(seg):
            prev = segs[i - 1] if i else "item"
            base = re.sub(r"[^A-Za-z0-9]", "", prev[:-1] if prev.endswith("s") and len(prev) > 2 else prev)
            name = (base[:1].lower() + base[1:] + "Id") if base else "id"
            while name in values:
                name += "2"
            values[name] = seg
            out.append("{" + name + "}")
        else:
            out.append(seg)
    return "/" + "/".join(out), values


# ── one request -> operation ─────────────────────────────────────────
def _operation(spec: dict, method: str, url: str, headers: list, body_text: Optional[str],
               content_type: str, form: Optional[list] = None, basic_user: bool = False) -> tuple:
    parsed = urllib.parse.urlsplit(url)
    if not parsed.scheme:
        raise ApidogError(f"URL needs http:// or https://: {url}")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path, values = template_path(parsed.path or "/")
    op = {"summary": f"{method.upper()} {path}", "parameters": [], "responses": {}}
    for name, val in values.items():
        op["parameters"].append({"name": name, "in": "path", "required": True,
                                 "schema": {"type": "integer" if val.isdigit() else "string"},
                                 "example": int(val) if val.isdigit() else val})
    for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        if not any(p["name"] == k and p["in"] == "query" for p in op["parameters"]):
            op["parameters"].append({"name": k, "in": "query", "schema": infer_schema(_json(v) if
                                     re.fullmatch(r"-?\d+(\.\d+)?|true|false", v) else v),
                                     "example": v})
    schemes = spec.setdefault("components", {}).setdefault("securitySchemes", {})
    security = None
    for k, v in headers:
        kl = k.lower()
        if kl == "authorization":
            kind = v.split(" ", 1)[0].lower()
            if kind == "bearer":
                schemes["bearerAuth"] = {"type": "http", "scheme": "bearer"}
                security = "bearerAuth"
            elif kind == "basic":
                schemes["basicAuth"] = {"type": "http", "scheme": "basic"}
                security = "basicAuth"
        elif kl in ("x-api-key", "api-key"):
            schemes["apiKeyAuth"] = {"type": "apiKey", "in": "header", "name": k}
            security = "apiKeyAuth"
        elif kl not in _SKIP_HEADERS and not kl.startswith(("sec-", ":")):
            op["parameters"].append({"name": k, "in": "header", "schema": {"type": "string"},
                                     "example": v})
    if basic_user:
        schemes["basicAuth"] = {"type": "http", "scheme": "basic"}
        security = "basicAuth"
    if security:
        op["security"] = [{security: []}]
    if form:
        props = {k: ({"type": "string", "format": "binary"} if v.startswith("@") else {"type": "string"})
                 for k, v in form}
        ctype = "multipart/form-data"
        op["requestBody"] = {"content": {ctype: {"schema": {"type": "object", "properties": props}}}}
    elif body_text:
        data = _json(body_text)
        if data is not None and ("json" in content_type or not content_type):
            op["requestBody"] = {"required": True, "content": {"application/json": {
                "schema": infer_schema(data), "example": data}}}
        elif "x-www-form-urlencoded" in content_type or (not content_type and "=" in body_text):
            pairs = urllib.parse.parse_qsl(body_text, keep_blank_values=True)
            op["requestBody"] = {"content": {"application/x-www-form-urlencoded": {"schema": {
                "type": "object", "properties": {k: {"type": "string"} for k, _ in pairs}}}}}
        else:
            op["requestBody"] = {"content": {content_type or "text/plain": {
                "schema": {"type": "string"}, "example": body_text}}}
    if not op["parameters"]:
        del op["parameters"]
    return origin, path, op


# ── cURL ─────────────────────────────────────────────────────────────
def parse_curl(command: str) -> dict:
    text = re.sub(r"\\\r?\n", " ", command.strip())
    try:
        tokens = shlex.split(text)
    except ValueError as e:
        raise ApidogError(f"Cannot parse curl command: {e}")
    if not tokens or tokens[0] != "curl":
        raise ApidogError("Not a curl command (must start with 'curl')")
    method, url, headers, data, form, user, get = None, None, [], [], [], False, False
    takes_value = {"-X", "--request", "-H", "--header", "-d", "--data", "--data-raw",
                   "--data-binary", "--data-ascii", "--data-urlencode", "--json", "-F", "--form",
                   "-u", "--user", "--url", "-b", "--cookie", "-A", "--user-agent", "-e",
                   "--referer", "-o", "--output", "-m", "--max-time", "--connect-timeout",
                   "-x", "--proxy", "--cacert", "--cert", "-w", "--write-out"}
    i = 1
    while i < len(tokens):
        t = tokens[i]
        val = tokens[i + 1] if i + 1 < len(tokens) else ""
        if t.startswith("--") and "=" in t:
            t, val = t.split("=", 1)
            i -= 1
        if t in ("-X", "--request"):
            method = val.upper()
        elif t in ("-H", "--header"):
            k, _, v = val.partition(":")
            headers.append((k.strip(), v.strip()))
        elif t in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii", "--data-urlencode"):
            data.append(val)
        elif t == "--json":
            data.append(val)
            headers.append(("Content-Type", "application/json"))
        elif t in ("-F", "--form"):
            k, _, v = val.partition("=")
            form.append((k, v))
        elif t in ("-u", "--user"):
            user = True
        elif t == "--url":
            url = val
        elif t in ("-G", "--get"):
            get = True
            i += 1
            continue
        elif t in takes_value:
            pass
        elif t.startswith("-"):
            i += 1
            continue
        else:
            url = url or t
            i += 1
            continue
        i += 2
    if not url:
        raise ApidogError("No URL in curl command")
    body = "&".join(data) if data else None
    if get and body:
        url += ("&" if "?" in url else "?") + body
        body = None
    method = method or ("POST" if body or form else "GET")
    ctype = next((v for k, v in headers if k.lower() == "content-type"), "")
    return {"method": method, "url": url, "headers": headers, "body": body,
            "content_type": ctype, "form": form, "user": user}


def import_curl(commands: list, spec: Optional[dict] = None) -> dict:
    spec = spec if spec is not None else new_spec("Imported API")
    for cmd in commands:
        req = parse_curl(cmd)
        origin, path, op = _operation(spec, req["method"], req["url"], req["headers"],
                                      req["body"], req["content_type"], req["form"], req["user"])
        op["responses"]["200"] = {"description": "OK"}
        spec.setdefault("servers", [{"url": origin}])
        spec["paths"].setdefault(path, {})[req["method"].lower()] = op
    _tidy(spec)
    return spec


def split_curl_commands(text: str) -> list:
    """A file may hold several curl commands; each starts at a line beginning with 'curl'."""
    cmds, cur = [], []
    for line in text.splitlines():
        if line.lstrip().startswith("curl ") and cur:
            cmds.append("\n".join(cur))
            cur = []
        if line.strip() and not line.lstrip().startswith("#"):
            cur.append(line)
    if cur:
        cmds.append("\n".join(cur))
    return cmds


# ── HAR ──────────────────────────────────────────────────────────────
_STATIC = re.compile(r"\.(js|mjs|css|png|jpe?g|gif|svg|ico|woff2?|ttf|map|webp|avif|html?)$", re.I)


def import_har(har: dict, host: Optional[str] = None, include_all: bool = False) -> dict:
    """Browser HAR export -> spec. Keeps JSON API calls (skip static files) and infers
    request/response schemas from the captured bodies."""
    entries = har.get("log", {}).get("entries") if isinstance(har, dict) else None
    if not isinstance(entries, list):
        raise ApidogError("Not a HAR file (no log.entries)")
    spec = new_spec(har.get("log", {}).get("pages", [{}])[0].get("title") or "Imported API"
                    if har.get("log", {}).get("pages") else "Imported API")
    origins = Counter()
    for e in entries:
        req, resp = e.get("request", {}), e.get("response", {})
        url, method = req.get("url", ""), req.get("method", "GET").upper()
        parts = urllib.parse.urlsplit(url)
        if not parts.scheme.startswith("http") or method.lower() not in HTTP_METHODS:
            continue
        if host and parts.hostname != host:
            continue
        rtype = resp.get("content", {}).get("mimeType", "")
        post = req.get("postData") or {}
        if not include_all and (_STATIC.search(parts.path) or
                                ("json" not in rtype and "json" not in post.get("mimeType", ""))):
            continue
        headers = [(h.get("name", ""), h.get("value", "")) for h in req.get("headers", [])]
        form = None
        if post.get("params") and "multipart" in post.get("mimeType", ""):
            form = [(p.get("name"), "@file" if p.get("fileName") else p.get("value", ""))
                    for p in post["params"]]
        origin, path, op = _operation(spec, method, url, headers, post.get("text"),
                                      post.get("mimeType", ""), form)
        origins[origin] += 1
        existing = spec["paths"].get(path, {}).get(method.lower())
        if existing:
            op = existing
        code = str(resp.get("status") or 200)
        if code not in op["responses"]:
            r = {"description": resp.get("statusText") or "Response"}
            body = _json(resp.get("content", {}).get("text"))
            if body is not None:
                r["content"] = {"application/json": {"schema": infer_schema(body), "example": body}}
            op["responses"][code] = r
        spec["paths"].setdefault(path, {})[method.lower()] = op
    if not spec["paths"]:
        raise ApidogError("No JSON API calls found in the HAR (try --all or --host)")
    spec["servers"] = [{"url": o} for o, _ in origins.most_common()]
    _tidy(spec)
    return spec


def _tidy(spec: dict):
    if not spec.get("components", {}).get("securitySchemes"):
        spec.get("components", {}).pop("securitySchemes", None)
    for item in spec["paths"].values():
        for op in item.values():
            if not op.get("responses"):
                op["responses"] = {"200": {"description": "OK"}}


# ── Swagger 2.0 -> OpenAPI 3.0 ───────────────────────────────────────
def _rewrite_refs(node):
    if isinstance(node, dict):
        return {k: (v.replace("#/definitions/", "#/components/schemas/")
                    .replace("#/parameters/", "#/components/parameters/")
                    .replace("#/responses/", "#/components/responses/")
                    if k == "$ref" and isinstance(v, str) else _rewrite_refs(v))
                for k, v in node.items()}
    if isinstance(node, list):
        return [_rewrite_refs(v) for v in node]
    return node


_PARAM_SCHEMA_KEYS = ("type", "format", "items", "enum", "default", "minimum", "maximum",
                      "minLength", "maxLength", "pattern", "minItems", "maxItems", "uniqueItems",
                      "multipleOf", "exclusiveMinimum", "exclusiveMaximum")


def _param3(p: dict) -> dict:
    if "$ref" in p:
        return p
    out = {k: p[k] for k in ("name", "in", "description", "required") if k in p}
    out["schema"] = {k: p[k] for k in _PARAM_SCHEMA_KEYS if k in p}
    if p.get("type") == "file":
        out["schema"] = {"type": "string", "format": "binary"}
    if "x-example" in p:
        out["example"] = p["x-example"]
    return out


def _response3(r: dict, produces: list) -> dict:
    if "$ref" in r:
        return r
    out = {"description": r.get("description", "")}
    if "schema" in r:
        out["content"] = {ct: {"schema": r["schema"]} for ct in produces}
        for ct, ex in (r.get("examples") or {}).items():
            if ct in out["content"]:
                out["content"][ct]["example"] = ex
    if r.get("headers"):
        out["headers"] = {k: {"description": h.get("description", ""),
                              "schema": {kk: h[kk] for kk in _PARAM_SCHEMA_KEYS if kk in h}}
                          for k, h in r["headers"].items()}
    return out


def swagger2_to_openapi3(sw: dict) -> dict:
    sw = _rewrite_refs(copy.deepcopy(sw))
    spec = {"openapi": "3.0.3", "info": sw.get("info", {"title": "API", "version": "1.0.0"}),
            "paths": {}, "components": {"schemas": sw.get("definitions", {})}}
    host = sw.get("host")
    if host:
        base = sw.get("basePath", "")
        spec["servers"] = [{"url": f"{s}://{host}{base}"} for s in sw.get("schemes") or ["https"]]
    elif sw.get("basePath"):
        spec["servers"] = [{"url": sw["basePath"]}]
    for key in ("tags", "security", "externalDocs"):
        if key in sw:
            spec[key] = sw[key]
    consumes0 = sw.get("consumes") or ["application/json"]
    produces0 = sw.get("produces") or ["application/json"]
    if sw.get("parameters"):
        spec["components"]["parameters"] = {k: _param3(v) for k, v in sw["parameters"].items()
                                            if v.get("in") not in ("body", "formData")}
    if sw.get("responses"):
        spec["components"]["responses"] = {k: _response3(v, produces0)
                                           for k, v in sw["responses"].items()}
    schemes = {}
    for name, d in (sw.get("securityDefinitions") or {}).items():
        t = d.get("type")
        if t == "basic":
            schemes[name] = {"type": "http", "scheme": "basic"}
        elif t == "apiKey":
            schemes[name] = {"type": "apiKey", "in": d.get("in", "header"), "name": d.get("name")}
        elif t == "oauth2":
            flow = {"accessCode": "authorizationCode", "application": "clientCredentials"}.get(
                d.get("flow"), d.get("flow", "implicit"))
            body = {"scopes": d.get("scopes", {})}
            if d.get("authorizationUrl"):
                body["authorizationUrl"] = d["authorizationUrl"]
            if d.get("tokenUrl"):
                body["tokenUrl"] = d["tokenUrl"]
            schemes[name] = {"type": "oauth2", "flows": {flow: body}}
        if name in schemes and d.get("description"):
            schemes[name]["description"] = d["description"]
    if schemes:
        spec["components"]["securitySchemes"] = schemes
    for path, item in (sw.get("paths") or {}).items():
        new_item = {}
        shared = item.get("parameters", [])
        if shared:
            new_item["parameters"] = [_param3(p) for p in shared if p.get("in") not in ("body", "formData")]
        for m in HTTP_METHODS:
            op = item.get(m)
            if not isinstance(op, dict):
                continue
            consumes = op.get("consumes") or consumes0
            produces = op.get("produces") or produces0
            new = {k: v for k, v in op.items() if k not in
                   ("parameters", "responses", "consumes", "produces", "schemes")}
            params, form = [], {}
            for p in op.get("parameters", []) + [p for p in shared if p.get("in") in ("body", "formData")]:
                if p.get("in") == "body":
                    new["requestBody"] = {"required": bool(p.get("required")),
                                          "content": {ct: {"schema": p.get("schema", {})} for ct in consumes}}
                    if p.get("description"):
                        new["requestBody"]["description"] = p["description"]
                elif p.get("in") == "formData":
                    form[p["name"]] = _param3(p)["schema"]
                    if p.get("required"):
                        form.setdefault("__required__", []).append(p["name"])
                else:
                    params.append(_param3(p))
            if form:
                req = form.pop("__required__", [])
                ct = "multipart/form-data" if any(v.get("format") == "binary" for v in form.values()) \
                    or "multipart/form-data" in consumes else "application/x-www-form-urlencoded"
                sch = {"type": "object", "properties": form}
                if req:
                    sch["required"] = req
                new["requestBody"] = {"content": {ct: {"schema": sch}}}
            if params:
                new["parameters"] = params
            new["responses"] = {str(c): _response3(r, produces)
                                for c, r in (op.get("responses") or {"200": {"description": "OK"}}).items()}
            new_item[m] = new
        spec["paths"][path] = new_item
    return spec


# ── loading files / URLs ─────────────────────────────────────────────
def parse_document(text: str, name: str = "") -> dict:
    try:
        if name.lower().endswith((".yaml", ".yml")) or not text.lstrip().startswith(("{", "[")):
            import yaml
            return yaml.safe_load(text)
        return json.loads(text)
    except Exception as e:
        raise ApidogError(f"Cannot parse {name or 'document'}: {e}")


def fetch(url: str, timeout: float = 30.0) -> str:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "cli-apispec",
                                                   "Accept": "application/json, application/yaml, */*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="replace")
    except Exception as e:
        raise ApidogError(f"Cannot fetch {url}: {e}")


def to_openapi3(doc: dict) -> dict:
    if not isinstance(doc, dict):
        raise ApidogError("Not an OpenAPI/Swagger document")
    if str(doc.get("swagger", "")).startswith("2"):
        return swagger2_to_openapi3(doc)
    if str(doc.get("openapi", "")).startswith("3"):
        doc.setdefault("paths", {})
        return doc
    raise ApidogError("Not an OpenAPI 3.x or Swagger 2.0 document")


# ── merge ────────────────────────────────────────────────────────────
def merge(target: dict, source: dict, force: bool = False) -> dict:
    """Copy endpoints, schemas, security schemes and tags from source into target.
    Existing ones are kept unless force."""
    report = {"endpoints_added": [], "endpoints_skipped": [], "schemas_added": [],
              "schemas_skipped": []}
    for path, item in source.get("paths", {}).items():
        dest = target.setdefault("paths", {}).setdefault(path, {})
        for m, op in item.items():
            label = f"{m.upper()} {path}"
            if m not in HTTP_METHODS:
                dest.setdefault(m, op)
                continue
            if m in dest and not force:
                report["endpoints_skipped"].append(label)
            else:
                dest[m] = op
                report["endpoints_added"].append(label)
    for section in ("schemas", "securitySchemes", "parameters", "responses"):
        src = source.get("components", {}).get(section, {})
        if not src:
            continue
        dst = target.setdefault("components", {}).setdefault(section, {})
        for name, val in src.items():
            if name in dst and dst[name] != val and not force:
                if section == "schemas":
                    report["schemas_skipped"].append(name)
                continue
            if section == "schemas" and name not in dst:
                report["schemas_added"].append(name)
            dst[name] = val
    have = {t.get("name") for t in target.get("tags", []) if isinstance(t, dict)}
    for t in source.get("tags", []):
        if isinstance(t, dict) and t.get("name") not in have:
            target.setdefault("tags", []).append(t)
    if not target.get("servers") and source.get("servers"):
        target["servers"] = source["servers"]
    return report
