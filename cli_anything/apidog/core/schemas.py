"""components.schemas editing."""

import json
from typing import Optional

from .spec import ApidogError

_TYPES = {"string", "integer", "number", "boolean", "array", "object"}


def _schemas(spec: dict) -> dict:
    return spec.setdefault("components", {}).setdefault("schemas", {})


def find_refs(node, name: str, _out=None) -> int:
    """Count $ref occurrences pointing at schema `name` anywhere under `node`."""
    target = f"#/components/schemas/{name}"
    n = 0
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and v == target:
                n += 1
            else:
                n += find_refs(v, name)
    elif isinstance(node, list):
        for v in node:
            n += find_refs(v, name)
    return n


def used_by(spec: dict, name: str) -> int:
    total = find_refs(spec.get("paths", {}), name)
    for other, sch in spec.get("components", {}).get("schemas", {}).items():
        if other != name:
            total += find_refs(sch, name)
    return total


def list_schemas(spec: dict) -> list:
    out = []
    for name, sch in _schemas(spec).items():
        out.append({"name": name, "type": sch.get("type", "object"),
                    "properties": len(sch.get("properties", {})),
                    "used_by": used_by(spec, name)})
    return out


def get(spec: dict, name: str) -> dict:
    s = _schemas(spec).get(name)
    if s is None:
        raise ApidogError(f"No such schema: {name}")
    return s


def type_schema(typ: str) -> dict:
    """'string' | '$Other' | 'array' | 'array<T>' (T itself any of these) -> schema.
    Arrays always get `items`, which OpenAPI 3.0 requires."""
    if typ.startswith("$") and len(typ) > 1:
        return {"$ref": f"#/components/schemas/{typ[1:]}"}
    if typ == "array":
        return {"type": "array", "items": {}}
    if typ.startswith("array<") and typ.endswith(">"):
        return {"type": "array", "items": type_schema(typ[6:-1])}
    if typ not in _TYPES:
        raise ApidogError(f"Bad type '{typ}' (use one of {sorted(_TYPES)}, "
                          "$SchemaName or array<Type>)")
    return {"type": typ}


ATTR_KEYS = ("format", "enum", "desc", "example", "default", "nullable",
             "min", "max", "pattern")
_REQUIRED_WORDS = ("required", "true", "1")


def parse_flags(tokens) -> tuple:
    """Tokens after the type: 'required', 'nullable' or key=value (ATTR_KEYS).
    A token that is neither continues the previous value, so values may hold ':'
    (desc=See: docs, example=http://x). Returns (required, attrs)."""
    required, attrs, last = False, {}, None
    for tok in tokens:
        key, eq, val = tok.partition("=")
        if eq and key in ATTR_KEYS:
            attrs[key], last = val, key
        elif tok.lower() in ("required", "nullable"):
            if tok.lower() == "required":
                required = True
            else:
                attrs["nullable"] = "true"
        elif last is not None:
            attrs[last] += ":" + tok
        elif tok.lower() in _REQUIRED_WORDS:
            required = True
        elif tok == "":
            continue
        else:
            raise ApidogError(f"Unknown flag '{tok}' (use required, nullable or "
                              f"key=value with key in {', '.join(ATTR_KEYS)})")
    return required, attrs


def _coerce(value: str, typ: Optional[str]):
    if typ == "integer":
        try:
            return int(value)
        except ValueError:
            raise ApidogError(f"'{value}' is not an integer")
    if typ == "number":
        try:
            return float(value)
        except ValueError:
            raise ApidogError(f"'{value}' is not a number")
    if typ == "boolean":
        if value.lower() not in ("true", "false"):
            raise ApidogError(f"'{value}' is not true/false")
        return value.lower() == "true"
    if typ in ("object", "array"):
        try:
            return json.loads(value)
        except ValueError:
            raise ApidogError(f"'{value}' is not valid JSON for a {typ}")
    return value


def apply_attrs(schema: dict, attrs: dict) -> dict:
    """Put parsed attributes on a schema from type_schema(). On a $ref they wrap it in
    allOf, since OpenAPI 3.0 ignores keywords next to $ref. For arrays, format/enum/
    pattern describe the items and min/max the item count."""
    if not attrs:
        return schema
    if "$ref" in schema:
        schema = {"allOf": [schema]}
    target = schema.get("items", schema) if schema.get("type") == "array" else schema
    typ, ttyp = schema.get("type"), target.get("type")
    for key, val in attrs.items():
        if key == "desc":
            schema["description"] = val
        elif key == "nullable":
            schema["nullable"] = _coerce(val, "boolean")
        elif key == "format":
            target["format"] = val
        elif key == "pattern":
            target["pattern"] = val
        elif key == "enum":
            target["enum"] = [_coerce(v, ttyp) for v in val.split("|")]
        elif key in ("example", "default"):
            schema[key] = _coerce(val, typ)
        elif key in ("min", "max"):
            num = _coerce(val, "number")
            num = int(num) if num == int(num) else num
            if typ == "string":
                name = "minLength" if key == "min" else "maxLength"
            elif typ == "array":
                name = "minItems" if key == "min" else "maxItems"
            elif typ in ("integer", "number"):
                name = "minimum" if key == "min" else "maximum"
            else:
                raise ApidogError(f"{key}= needs a string, number, integer or array type")
            schema[name] = num
    return schema


def parse_field(text: str) -> tuple:
    """'name:type[:required][:nullable][:key=value...]' -> (name, schema, required)."""
    parts = text.split(":")
    if len(parts) < 2 or not parts[0]:
        raise ApidogError(f"Bad field '{text}', expected name:type[:required][:key=value]")
    name, typ = parts[0], parts[1]
    required, attrs = parse_flags(parts[2:])
    return name, apply_attrs(type_schema(typ), attrs), required


def add(spec: dict, name: str, fields=(), json_def: Optional[str] = None,
        description: str = "", force: bool = False) -> dict:
    schemas = _schemas(spec)
    if name in schemas and not force:
        raise ApidogError(f"Schema exists: {name} (use --force to replace)")
    if json_def:
        try:
            sch = json.loads(json_def)
        except json.JSONDecodeError as e:
            raise ApidogError(f"Invalid schema JSON: {e}")
        if not isinstance(sch, dict):
            raise ApidogError("Schema JSON must be an object")
    else:
        props, req = {}, []
        for f in fields:
            fname, fs, required = parse_field(f)
            props[fname] = fs
            if required:
                req.append(fname)
        sch = {"type": "object", "properties": props}
        if req:
            sch["required"] = req
    if description:
        sch["description"] = description
    schemas[name] = sch
    return sch


def remove(spec: dict, name: str, force: bool = False):
    get(spec, name)
    n = used_by(spec, name)
    if n and not force:
        raise ApidogError(f"Schema '{name}' is referenced {n} time(s); use --force to remove anyway")
    del spec["components"]["schemas"][name]
