"""securitySchemes, security requirements, tags and named examples."""

import json
import os
from typing import Optional

from .endpoints import get as get_op
from .spec import ApidogError, iter_operations

TYPES = ("bearer", "basic", "apikey", "oauth2", "openid")


def _schemes(spec: dict) -> dict:
    return spec.setdefault("components", {}).setdefault("securitySchemes", {})


def add_scheme(spec: dict, name: str, kind: str, location: str = "header",
               param_name: Optional[str] = None, bearer_format: Optional[str] = None,
               flow: str = "authorizationCode", token_url: Optional[str] = None,
               auth_url: Optional[str] = None, scopes=(), openid_url: Optional[str] = None,
               description: str = "", force: bool = False) -> dict:
    kind = kind.lower()
    if kind not in TYPES:
        raise ApidogError(f"Bad type '{kind}' (use {', '.join(TYPES)})")
    schemes = _schemes(spec)
    if name in schemes and not force:
        raise ApidogError(f"Security scheme exists: {name} (use --force to replace)")
    if kind == "bearer":
        sch = {"type": "http", "scheme": "bearer"}
        if bearer_format:
            sch["bearerFormat"] = bearer_format
    elif kind == "basic":
        sch = {"type": "http", "scheme": "basic"}
    elif kind == "apikey":
        if location not in ("header", "query", "cookie"):
            raise ApidogError("--in must be header, query or cookie")
        sch = {"type": "apiKey", "in": location, "name": param_name or "X-API-Key"}
    elif kind == "openid":
        if not openid_url:
            raise ApidogError("openid needs --openid-url")
        sch = {"type": "openIdConnect", "openIdConnectUrl": openid_url}
    else:
        flows = {"authorizationCode": ("authorizationUrl", "tokenUrl"),
                 "clientCredentials": ("tokenUrl",), "password": ("tokenUrl",),
                 "implicit": ("authorizationUrl",)}
        if flow not in flows:
            raise ApidogError(f"Bad flow '{flow}' (use {', '.join(flows)})")
        urls = {"authorizationUrl": auth_url, "tokenUrl": token_url}
        body = {}
        for key in flows[flow]:
            if not urls[key]:
                raise ApidogError(f"oauth2 {flow} needs --{'auth-url' if key == 'authorizationUrl' else 'token-url'}")
            body[key] = urls[key]
        body["scopes"] = {}
        for sc in scopes:
            scope, _, desc = sc.partition("=")
            body["scopes"][scope] = desc or scope
        sch = {"type": "oauth2", "flows": {flow: body}}
    if description:
        sch["description"] = description
    schemes[name] = sch
    return sch


def _all_requirements(spec: dict):
    """(holder, key) for every security list: global and per operation."""
    if "security" in spec:
        yield spec, "global"
    for method, path, op in iter_operations(spec):
        if "security" in op:
            yield op, f"{method} {path}"


def scheme_usage(spec: dict, name: str) -> list:
    return [where for holder, where in _all_requirements(spec)
            if any(name in req for req in holder["security"])]


def remove_scheme(spec: dict, name: str, force: bool = False):
    if name not in spec.get("components", {}).get("securitySchemes", {}):
        raise ApidogError(f"No such security scheme: {name}")
    used = scheme_usage(spec, name)
    if used and not force:
        raise ApidogError(f"'{name}' is used by {', '.join(used)}; use --force to remove it there too")
    for holder, _ in list(_all_requirements(spec)):
        holder["security"] = [{k: v for k, v in req.items() if k != name}
                              for req in holder["security"]]
        holder["security"] = [r for r in holder["security"] if r]
    del spec["components"]["securitySchemes"][name]


def list_schemes(spec: dict) -> list:
    out = []
    for name, s in spec.get("components", {}).get("securitySchemes", {}).items():
        kind = s.get("scheme") if s.get("type") == "http" else s.get("type")
        detail = s.get("name", "") if s.get("type") == "apiKey" else \
            ",".join(s.get("flows", {})) if s.get("type") == "oauth2" else s.get("bearerFormat", "")
        out.append({"name": name, "type": kind, "detail": detail,
                    "global": any(name in r for r in spec.get("security", [])),
                    "used_by": len(scheme_usage(spec, name))})
    return out


def parse_requirements(spec: dict, items) -> list:
    """Each item is one alternative: 'a', 'a+b' (both needed) or 'oauth:read|write'."""
    schemes = spec.get("components", {}).get("securitySchemes", {})
    reqs = []
    for item in items:
        req = {}
        for part in item.split("+"):
            name, _, scopes = part.strip().partition(":")
            if name not in schemes:
                raise ApidogError(f"Unknown security scheme '{name}' "
                                  f"(have: {', '.join(schemes) or 'none'}; add it with `security add`)")
            req[name] = [s for s in scopes.split("|") if s]
        reqs.append(req)
    return reqs


def set_requirement(spec: dict, holder: dict, items, none: bool = False, inherit: bool = False):
    if sum(bool(x) for x in (items, none, inherit)) != 1:
        raise ApidogError("Give -S SCHEME (repeatable), or --none, or --inherit")
    if inherit:
        holder.pop("security", None)
    elif none:
        holder["security"] = []
    else:
        holder["security"] = parse_requirements(spec, items)
    return holder.get("security")


def set_endpoint_security(spec: dict, method: str, path: str, items, none=False, inherit=False):
    return set_requirement(spec, get_op(spec, method, path), items, none, inherit)


def set_global_security(spec: dict, items, none=False):
    if not items and not none:
        raise ApidogError("Give -S SCHEME (repeatable) or --none")
    if none:
        spec.pop("security", None)
        return []
    spec["security"] = parse_requirements(spec, items)
    return spec["security"]


# ── tags ─────────────────────────────────────────────────────────────
def list_tags(spec: dict) -> list:
    counts = {}
    for _, _, op in iter_operations(spec):
        for t in op.get("tags", []):
            counts[t] = counts.get(t, 0) + 1
    declared = {t["name"]: t for t in spec.get("tags", []) if isinstance(t, dict) and t.get("name")}
    names = list(declared) + [t for t in counts if t not in declared]
    return [{"name": n, "description": declared.get(n, {}).get("description", ""),
             "endpoints": counts.get(n, 0)} for n in names]


def set_tag(spec: dict, name: str, description: Optional[str] = None,
            docs_url: Optional[str] = None) -> dict:
    tags = spec.setdefault("tags", [])
    tag = next((t for t in tags if isinstance(t, dict) and t.get("name") == name), None)
    if tag is None:
        tag = {"name": name}
        tags.append(tag)
    if description is not None:
        tag["description"] = description
    if docs_url:
        tag["externalDocs"] = {"url": docs_url}
    return tag


def rename_tag(spec: dict, old: str, new: str) -> int:
    n = 0
    for _, _, op in iter_operations(spec):
        if old in op.get("tags", []):
            op["tags"] = [new if t == old else t for t in op["tags"]]
            n += 1
    found = False
    for t in spec.get("tags", []):
        if isinstance(t, dict) and t.get("name") == old:
            t["name"], found = new, True
    if not n and not found:
        raise ApidogError(f"No such tag: {old}")
    return n


def remove_tag(spec: dict, name: str, force: bool = False):
    users = [f"{m} {p}" for m, p, op in iter_operations(spec) if name in op.get("tags", [])]
    declared = any(isinstance(t, dict) and t.get("name") == name for t in spec.get("tags", []))
    if not users and not declared:
        raise ApidogError(f"No such tag: {name}")
    if users and not force:
        raise ApidogError(f"Tag '{name}' is used by {len(users)} endpoint(s); use --force "
                          "to remove it from them too")
    for _, _, op in iter_operations(spec):
        if name in op.get("tags", []):
            op["tags"] = [t for t in op["tags"] if t != name]
            if not op["tags"]:
                del op["tags"]
    if "tags" in spec:
        spec["tags"] = [t for t in spec["tags"] if not (isinstance(t, dict) and t.get("name") == name)]
        if not spec["tags"]:
            del spec["tags"]


# ── named examples ───────────────────────────────────────────────────
def parse_value(text: str):
    if text.startswith("@"):
        if not os.path.isfile(text[1:]):
            raise ApidogError(f"File not found: {text[1:]}")
        with open(text[1:], encoding="utf-8") as f:
            text = f.read()
    try:
        return json.loads(text)
    except ValueError as e:
        raise ApidogError(f"Example must be JSON: {e}")


def _media(spec: dict, method: str, path: str, code: Optional[str], request: bool,
           content_type: str, create: bool) -> dict:
    op = get_op(spec, method, path)
    if request:
        holder = op.get("requestBody")
        if holder is None:
            raise ApidogError(f"{method.upper()} {path} has no request body (set-body first)")
        where = "request body"
    else:
        code = code or next((c for c in op.get("responses", {}) if c.startswith("2")), None)
        holder = op.get("responses", {}).get(code)
        if holder is None:
            raise ApidogError(f"{method.upper()} {path} has no response {code}")
        where = f"response {code}"
    content = holder.setdefault("content", {}) if create else holder.get("content", {})
    if content_type not in content:
        if not create:
            raise ApidogError(f"No {content_type} content on {where}")
        content[content_type] = {}
    return content[content_type]


def add_example(spec: dict, method: str, path: str, name: str, value, code: Optional[str] = None,
                request: bool = False, summary: str = "", content_type: str = "application/json",
                force: bool = False) -> dict:
    media = _media(spec, method, path, code, request, content_type, True)
    examples = media.setdefault("examples", {})
    if name in examples and not force:
        raise ApidogError(f"Example '{name}' exists (use --force to replace)")
    if "example" in media:  # OpenAPI forbids example + examples together; keep it as 'default'
        examples.setdefault("default", {"value": media.pop("example")})
    ex = {"value": value}
    if summary:
        ex["summary"] = summary
    examples[name] = ex
    return ex


def remove_example(spec: dict, method: str, path: str, name: str, code: Optional[str] = None,
                   request: bool = False, content_type: str = "application/json"):
    media = _media(spec, method, path, code, request, content_type, False)
    if name not in media.get("examples", {}):
        raise ApidogError(f"No example '{name}'")
    del media["examples"][name]
    if not media["examples"]:
        del media["examples"]
