"""Endpoint (operation) editing."""

import re
from typing import Optional

from .schemas import apply_attrs, parse_flags, type_schema
from .spec import ApidogError, HTTP_METHODS, iter_operations

_PARAM_TYPES = {"string", "integer", "number", "boolean", "array", "object"}


def _norm_method(method: str) -> str:
    m = method.lower()
    if m not in HTTP_METHODS:
        raise ApidogError(f"Invalid HTTP method: {method}")
    return m


def _norm_path(path: str) -> str:
    if not path.startswith("/"):
        raise ApidogError(f"Path must start with '/': {path}")
    return path


_FLAG_WORDS = ("required", "nullable", "true", "1")


def parse_param(text: str) -> dict:
    """'name:in[:type][:required][:key=value...]' -> OpenAPI parameter object.
    Keys as in schemas.ATTR_KEYS; desc/example land on the parameter itself."""
    parts = text.split(":")
    if len(parts) < 2 or not parts[0]:
        raise ApidogError(f"Bad param '{text}', expected name:in[:type][:required][:key=value]")
    name, loc, rest = parts[0], parts[1], parts[2:]
    typ = "string"
    if rest and "=" not in rest[0] and rest[0].lower() not in _FLAG_WORDS:
        typ, rest = rest[0] or "string", rest[1:]
    if loc not in ("path", "query", "header", "cookie"):
        raise ApidogError(f"Bad param location '{loc}' (path|query|header|cookie)")
    required, attrs = parse_flags(rest)
    schema = type_schema(typ)
    if "$ref" in schema or schema.get("type") not in _PARAM_TYPES:
        raise ApidogError(f"Bad param type '{typ}'")
    param = {"name": name, "in": loc, "required": required or loc == "path"}
    desc = attrs.pop("desc", None)
    example = attrs.pop("example", None)
    if desc is not None:
        param["description"] = desc
    param["schema"] = apply_attrs(schema, attrs)
    if example is not None:
        param["example"] = apply_attrs(dict(schema), {"example": example})["example"]
    return param


def ref(name: str) -> dict:
    return {"$ref": f"#/components/schemas/{name}"}


def content_schema(spec: dict, text: str) -> dict:
    """Body/response type: a schema name ('Pet'), '$Pet', 'array<$Pet>' or a plain type.
    Every schema it refers to must exist."""
    known = spec.get("components", {}).get("schemas", {})
    if text in known:
        return ref(text)
    if not (text.startswith(("$", "array<")) or text in _PARAM_TYPES):
        raise ApidogError(f"Unknown schema '{text}'")
    schema = type_schema(text)
    node, names = schema, []
    while isinstance(node, dict):  # type_schema output nests only through items
        if "$ref" in node:
            names.append(node["$ref"].rsplit("/", 1)[-1])
        node = node.get("items")
    for name in names:
        if name not in known:
            raise ApidogError(f"Unknown schema '{name}'")
    return schema


def parse_response(spec: dict, text: str, content_type: str = "application/json") -> tuple:
    """'code:description[:Schema]' -> (code, response object). The description may hold
    ':'; the last segment counts as the schema when it looks like one (a known schema
    name, $Name, array<...> or a plain type)."""
    code, _, rest = text.partition(":")
    if not re.fullmatch(r"[1-5][0-9X]{2}|default", code):
        raise ApidogError(f"Bad status code '{code}'")
    desc, schema_text = rest, ""
    if ":" in rest:
        head, tail = rest.rsplit(":", 1)
        known = spec.get("components", {}).get("schemas", {})
        if tail in known or tail.startswith(("$", "array<")) or tail in _PARAM_TYPES \
                or re.fullmatch(r"[A-Z][A-Za-z0-9_.-]*", tail):
            desc, schema_text = head, tail
    resp = {"description": desc or "Response"}
    if schema_text:
        try:
            resp["content"] = {content_type: {"schema": content_schema(spec, schema_text)}}
        except ApidogError as e:
            raise ApidogError(f"{e} in response {code}")
    return code, resp


def get(spec: dict, method: str, path: str) -> dict:
    m = _norm_method(method)
    op = spec.get("paths", {}).get(path, {}).get(m)
    if op is None:
        raise ApidogError(f"No such endpoint: {method.upper()} {path}")
    return op


def list_endpoints(spec: dict, tag: Optional[str] = None, query: Optional[str] = None) -> list:
    out = []
    for method, path, op in iter_operations(spec):
        if tag and tag not in op.get("tags", []):
            continue
        if query:
            hay = f"{path} {op.get('summary', '')} {op.get('operationId', '')}".lower()
            if query.lower() not in hay:
                continue
        out.append({
            "method": method, "path": path,
            "summary": op.get("summary", ""),
            "operationId": op.get("operationId", ""),
            "tags": op.get("tags", []),
            "deprecated": bool(op.get("deprecated")),
        })
    return out


def add(spec: dict, method: str, path: str, summary: str = "", description: str = "",
        tags=(), operation_id: str = "", params=(), body_schema: Optional[str] = None,
        responses=(), force: bool = False) -> dict:
    m, path = _norm_method(method), _norm_path(path)
    item = spec.setdefault("paths", {}).setdefault(path, {})
    if m in item and not force:
        raise ApidogError(f"Endpoint exists: {m.upper()} {path} (use --force to replace)")
    op: dict = {}
    if summary:
        op["summary"] = summary
    if description:
        op["description"] = description
    if tags:
        op["tags"] = list(tags)
    if operation_id:
        op["operationId"] = operation_id
    plist = [parse_param(p) for p in params]
    declared = {p["name"] for p in plist if p["in"] == "path"}
    for name in re.findall(r"\{([^}]+)\}", path):  # auto-declare template params
        if name not in declared:
            plist.append({"name": name, "in": "path", "required": True, "schema": {"type": "string"}})
    if plist:
        op["parameters"] = plist
    if body_schema:
        try:
            schema = content_schema(spec, body_schema)
        except ApidogError as e:
            raise ApidogError(f"{e} for request body")
        op["requestBody"] = {"required": True, "content": {"application/json": {"schema": schema}}}
    op["responses"] = dict(parse_response(spec, r) for r in responses)
    if not op["responses"]:
        op["responses"]["200"] = {"description": "OK"}
    item[m] = op
    return op


def set_param(spec: dict, method: str, path: str, text: str) -> dict:
    """Add a parameter, or replace the one with the same name and location."""
    op = get(spec, method, path)
    p = parse_param(text)
    if p["in"] == "path" and p["name"] not in re.findall(r"\{([^}]+)\}", path):
        raise ApidogError(f"'{p['name']}' is not in the path {path}; use rename-path to add it")
    plist = op.setdefault("parameters", [])
    for i, old in enumerate(plist):
        if isinstance(old, dict) and old.get("name") == p["name"] and old.get("in") == p["in"]:
            plist[i] = p
            break
    else:
        plist.append(p)
    return p


def remove_param(spec: dict, method: str, path: str, name: str, loc: Optional[str] = None):
    op = get(spec, method, path)
    plist = op.get("parameters", [])
    hits = [p for p in plist if isinstance(p, dict) and p.get("name") == name
            and (loc is None or p.get("in") == loc)]
    if not hits:
        raise ApidogError(f"No parameter '{name}'" + (f" in {loc}" if loc else "")
                          + f" on {method.upper()} {path}")
    if len(hits) > 1:
        raise ApidogError(f"'{name}' exists in several locations "
                          f"({', '.join(p['in'] for p in hits)}); pass --in")
    if hits[0].get("in") == "path" and name in re.findall(r"\{([^}]+)\}", path):
        raise ApidogError(f"'{name}' is part of the path; use rename-path to drop it")
    plist.remove(hits[0])
    if not plist:
        del op["parameters"]


def set_body(spec: dict, method: str, path: str, schema_text: str,
             content_type: str = "application/json", required: bool = True) -> dict:
    op = get(spec, method, path)
    try:
        schema = content_schema(spec, schema_text)
    except ApidogError as e:
        raise ApidogError(f"{e} for request body")
    op["requestBody"] = {"required": required, "content": {content_type: {"schema": schema}}}
    return op["requestBody"]


def remove_body(spec: dict, method: str, path: str):
    op = get(spec, method, path)
    if "requestBody" not in op:
        raise ApidogError(f"{method.upper()} {path} has no request body")
    del op["requestBody"]


def set_response(spec: dict, method: str, path: str, text: str,
                 content_type: str = "application/json") -> tuple:
    """Add a response, or replace the one with the same status code."""
    op = get(spec, method, path)
    code, resp = parse_response(spec, text, content_type)
    op.setdefault("responses", {})[code] = resp
    return code, resp


def remove_response(spec: dict, method: str, path: str, code: str):
    op = get(spec, method, path)
    responses = op.get("responses", {})
    if code not in responses:
        raise ApidogError(f"No response {code} on {method.upper()} {path}")
    if len(responses) == 1:
        raise ApidogError("An endpoint needs at least one response; add another first")
    del responses[code]


def remove(spec: dict, method: str, path: str):
    m = _norm_method(method)
    get(spec, method, path)
    del spec["paths"][path][m]
    if not any(k in spec["paths"][path] for k in HTTP_METHODS):
        del spec["paths"][path]


def update(spec: dict, method: str, path: str, summary=None, description=None,
           tags=None, operation_id=None, deprecated=None) -> dict:
    op = get(spec, method, path)
    if summary is not None:
        op["summary"] = summary
    if description is not None:
        op["description"] = description
    if tags is not None:
        op["tags"] = list(tags)
    if operation_id is not None:
        op["operationId"] = operation_id
    if deprecated is not None:
        if deprecated:
            op["deprecated"] = True
        else:
            op.pop("deprecated", None)
    return op


def rename_path(spec: dict, old: str, new: str):
    _norm_path(new)
    paths = spec.get("paths", {})
    if old not in paths:
        raise ApidogError(f"No such path: {old}")
    if new in paths:
        raise ApidogError(f"Path already exists: {new}")
    old_names = re.findall(r"\{([^}]+)\}", old)
    new_names = re.findall(r"\{([^}]+)\}", new)
    # Same number of template params: rename positionally ({id} -> {petId}) and keep
    # their type/description. Otherwise drop the ones gone and add the new ones.
    renames = dict(zip(old_names, new_names)) if len(old_names) == len(new_names) else {}
    item = paths[old]
    ops = [item[m] for m in HTTP_METHODS if isinstance(item.get(m), dict)]
    for holder in [item] + ops:
        plist = holder.get("parameters")
        if not isinstance(plist, list):
            continue
        kept = []
        for p in plist:
            if isinstance(p, dict) and p.get("in") == "path":
                p["name"] = renames.get(p.get("name"), p.get("name"))
                if p["name"] not in new_names:
                    continue
            kept.append(p)
        holder["parameters"] = kept
    for op in ops:
        declared = {p.get("name") for h in (item, op) for p in h.get("parameters", [])
                    if isinstance(p, dict) and p.get("in") == "path"}
        for name in new_names:
            if name not in declared:
                op.setdefault("parameters", []).append(
                    {"name": name, "in": "path", "required": True, "schema": {"type": "string"}})
    for holder in [item] + ops:
        if holder.get("parameters") == []:
            del holder["parameters"]
    spec["paths"] = {(new if k == old else k): v for k, v in paths.items()}
