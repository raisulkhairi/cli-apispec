"""Send real HTTP requests to a running API, using the spec for path templates, auth
and checking the response against the documented schema."""

import base64
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from . import envs
from .check import check
from .mock import _match
from .spec import ApidogError, HTTP_METHODS

_SENSITIVE = {"authorization", "proxy-authorization", "cookie", "x-api-key", "api-key"}


def _mask(value: str) -> str:
    value = str(value)
    if len(value) <= 8:
        return "****"
    prefix = value.split(" ", 1)[0] + " " if " " in value else ""
    return f"{prefix}****{value[-4:]}"


def find_operation(spec: dict, method: str, path: str):
    """(template, operation) for a template ('/pets/{id}') or concrete ('/pets/7') path."""
    m = method.lower()
    item = spec.get("paths", {}).get(path)
    if isinstance(item, dict) and isinstance(item.get(m), dict):
        return path, item[m]
    hit = _match(spec, method, path)
    return (hit[0], hit[1]) if hit else (None, None)


def _security_for(spec: dict, op: dict) -> list:
    reqs = op.get("security", spec.get("security", []))
    return reqs[0] if reqs else {}


def apply_auth(spec: dict, op: Optional[dict], ctx: dict, headers: dict, query: dict) -> list:
    """Fill auth from the operation's (or global) security using environment variables.
    Variable lookup: the scheme name first, then token/username/password/apiKey.
    Returns notes about auth that could not be filled."""
    notes = []
    if op is None:
        return notes
    lower = {k.lower() for k in headers}
    schemes = spec.get("components", {}).get("securitySchemes", {})
    for name in _security_for(spec, op):
        sch = schemes.get(name)
        if not isinstance(sch, dict):
            continue
        kind = sch.get("type")
        if kind == "http" and sch.get("scheme", "").lower() == "basic":
            if "authorization" in lower:
                continue
            user, pw = ctx.get(f"{name}.username", ctx.get("username")), \
                ctx.get(f"{name}.password", ctx.get("password"))
            if user is None:
                notes.append(f"{name}: set variables username/password for basic auth")
                continue
            raw = base64.b64encode(f"{user}:{pw or ''}".encode()).decode()
            headers["Authorization"] = f"Basic {raw}"
        elif kind in ("http", "oauth2", "openIdConnect"):
            if "authorization" in lower:
                continue
            token = ctx.get(name, ctx.get("token", ctx.get("accessToken")))
            if token is None:
                notes.append(f"{name}: set variable '{name}' or 'token' for bearer auth")
                continue
            headers["Authorization"] = f"Bearer {token}"
        elif kind == "apiKey":
            key = ctx.get(name, ctx.get("apiKey"))
            if key is None:
                notes.append(f"{name}: set variable '{name}' or 'apiKey'")
                continue
            where, pname = sch.get("in", "header"), sch.get("name", "X-API-Key")
            if where == "query":
                query.setdefault(pname, key)
            elif where == "cookie":
                headers["Cookie"] = "; ".join(filter(None, [headers.get("Cookie"), f"{pname}={key}"]))
            elif pname.lower() not in lower:
                headers[pname] = key
    return notes


def _parse_body(text: Optional[str]):
    if text is None:
        return None
    if text.startswith("@"):
        path = text[1:]
        if not os.path.isfile(path):
            raise ApidogError(f"Body file not found: {path}")
        with open(path, encoding="utf-8") as f:
            text = f.read()
    try:
        return json.loads(text)
    except ValueError:
        return text


def build(spec: dict, method: str, path: str, ctx: dict, path_params=None, query=None,
          headers=None, body=None, form=None, base_url: Optional[str] = None,
          auth: bool = True) -> dict:
    """Resolve variables, path params, auth and URL. Returns the prepared request."""
    if method.lower() not in HTTP_METHODS:
        raise ApidogError(f"Invalid HTTP method: {method}")
    method = method.upper()
    path = envs.interpolate(path, ctx)
    path_params = envs.interpolate(dict(path_params or {}), ctx)
    query = envs.interpolate(dict(query or {}), ctx)
    headers = envs.interpolate(dict(headers or {}), ctx)
    body = envs.interpolate(body, ctx)
    form = envs.interpolate(dict(form or {}), ctx)

    tpl, op = find_operation(spec, method, path)
    notes = []
    names = re.findall(r"\{([^}]+)\}", path)
    for name in names:
        if name in path_params:
            val = path_params[name]
        elif name in ctx:
            val = ctx[name]
        else:
            raise ApidogError(f"Path parameter '{name}' has no value (give -P {name}=VALUE)")
        path = path.replace("{" + name + "}", urllib.parse.quote(str(val), safe=""))
    if op:
        for p in op.get("parameters", []):
            if isinstance(p, dict) and p.get("required") and p.get("in") in ("query", "header"):
                have = query if p["in"] == "query" else {k.lower(): v for k, v in headers.items()}
                key = p["name"] if p["in"] == "query" else p["name"].lower()
                if key not in have:
                    notes.append(f"required {p['in']} parameter '{p['name']}' not sent")
    if auth:
        notes += apply_auth(spec, op, ctx, headers, query)

    base = (base_url or ctx.get("baseUrl") or "").rstrip("/")
    if not base:
        raise ApidogError("No base URL: add a server (project set --server), an environment "
                          "(env add NAME --base-url URL) or pass --base-url")
    url = base + path
    if query:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query, doseq=True)

    data = None
    if form:
        data = urllib.parse.urlencode(form).encode()
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif body is not None:
        if isinstance(body, (dict, list, int, float, bool)):
            data = json.dumps(body).encode()
            if not any(k.lower() == "content-type" for k in headers):
                headers["Content-Type"] = "application/json"
        else:
            data = str(body).encode()
    headers.setdefault("Accept", "application/json, */*")
    headers.setdefault("User-Agent", "cli-apispec")
    return {"method": method, "url": url, "headers": headers, "body": body if not form else form,
            "data": data, "template": tpl, "operation": op, "notes": notes}


def execute(prepared: dict, timeout: float = 30.0) -> dict:
    req = urllib.request.Request(prepared["url"], data=prepared["data"],
                                 headers=prepared["headers"], method=prepared["method"])
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, rheaders, raw = resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        status, rheaders, raw = e.code, dict(e.headers or {}), e.read() or b""
    except urllib.error.URLError as e:
        raise ApidogError(f"Request to {prepared['url']} failed: {e.reason}")
    except (socket.timeout, TimeoutError):
        raise ApidogError(f"Request to {prepared['url']} timed out after {timeout}s")
    elapsed = round((time.perf_counter() - start) * 1000, 1)
    text = raw.decode("utf-8", errors="replace")
    ctype = next((v for k, v in rheaders.items() if k.lower() == "content-type"), "")
    body = text
    if text and ("json" in ctype or text.lstrip()[:1] in ("{", "[")):
        try:
            body = json.loads(text)
        except ValueError:
            pass
    return {"status": status, "time_ms": elapsed, "headers": rheaders,
            "body": body if text else None, "size": len(raw)}


def response_schema(spec: dict, op: dict, status: int):
    """(declared code, schema or None, content type) for a status; None code = undocumented."""
    responses = (op or {}).get("responses", {})
    code = str(status)
    if code not in responses:
        wild = f"{code[0]}XX"
        code = wild if wild in responses else ("default" if "default" in responses else None)
    if code is None:
        return None, None, None
    content = responses[code].get("content", {})
    for ctype, media in content.items():
        if "json" in ctype:
            return code, media.get("schema"), ctype
    return code, None, None


def verify(spec: dict, op: Optional[dict], result: dict) -> dict:
    """Compare a response with the spec: documented status and schema conformance."""
    if op is None:
        return {"documented": False, "status_documented": False, "errors": [],
                "note": "endpoint not in spec"}
    code, schema, _ = response_schema(spec, op, result["status"])
    errors = []
    if schema is not None and isinstance(result["body"], (dict, list, str, int, float, bool)):
        errors = check(spec, schema, result["body"])
    return {"documented": True, "status_documented": code is not None, "matched_code": code,
            "errors": errors}


def send(spec: dict, spec_path: Optional[str], method: str, path: str, env: Optional[str] = None,
         variables: Optional[dict] = None, timeout: float = 30.0, **kw) -> dict:
    ctx = envs.resolve_context(spec, spec_path, env, variables)
    prepared = build(spec, method, path, ctx, **kw)
    result = execute(prepared, timeout)
    shown = {k: (_mask(v) if k.lower() in _SENSITIVE else v) for k, v in prepared["headers"].items()}
    return {
        "request": {"method": prepared["method"], "url": prepared["url"], "headers": shown,
                    "body": prepared["body"], "env": ctx["__env__"] or None},
        "endpoint": f"{prepared['method']} {prepared['template']}" if prepared["template"] else None,
        **result,
        "check": verify(spec, prepared["operation"], result),
        "notes": prepared["notes"],
    }
