"""components.schemas editing."""

import json
import re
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
            num = float(value)
            return int(num) if re.fullmatch(r"[+-]?\d+", value.strip()) else num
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


def _object(fields) -> dict:
    props, req = {}, []
    for f in fields:
        fname, fs, required = parse_field(f)
        props[fname] = fs
        if required:
            req.append(fname)
    sch = {"type": "object", "properties": props}
    if req:
        sch["required"] = req
    return sch


def _member(spec: dict, text: str) -> dict:
    """A composition member: a schema name ('Cat'), '$Cat' or a plain type."""
    if text in _schemas(spec):
        return {"$ref": f"#/components/schemas/{text}"}
    sch = type_schema(text)
    target = sch.get("$ref", "")
    if target and target.rsplit("/", 1)[-1] not in _schemas(spec):
        raise ApidogError(f"Unknown schema '{text}'")
    return sch


def add(spec: dict, name: str, fields=(), json_def: Optional[str] = None,
        description: str = "", force: bool = False, one_of=(), any_of=(), all_of=(),
        discriminator: Optional[str] = None) -> dict:
    """Object from fields, raw JSON, or a composition:
    one_of/any_of = alternatives, all_of = the listed schemas plus the given fields."""
    schemas = _schemas(spec)
    if name in schemas and not force:
        raise ApidogError(f"Schema exists: {name} (use --force to replace)")
    if sum(bool(x) for x in (json_def, one_of, any_of, all_of)) > 1:
        raise ApidogError("Use only one of --json-def, --one-of, --any-of, --all-of")
    if json_def:
        try:
            sch = json.loads(json_def)
        except json.JSONDecodeError as e:
            raise ApidogError(f"Invalid schema JSON: {e}")
        if not isinstance(sch, dict):
            raise ApidogError("Schema JSON must be an object")
    elif one_of or any_of:
        if fields:
            raise ApidogError("--one-of/--any-of take no --field (put fields in the member schemas)")
        members = one_of or any_of
        if len(members) < 2:
            raise ApidogError("Give at least two alternatives")
        sch = {"oneOf" if one_of else "anyOf": [_member(spec, m) for m in members]}
    elif all_of:
        sch = {"allOf": [_member(spec, m) for m in all_of]}
        if fields:
            sch["allOf"].append(_object(fields))
    else:
        sch = _object(fields)
    if discriminator:
        alts = sch.get("oneOf") or sch.get("anyOf")
        if not alts:
            raise ApidogError("--discriminator needs --one-of or --any-of")
        mapping = {}
        for m in alts:
            if "$ref" not in m:
                raise ApidogError("--discriminator needs schema names as alternatives")
            target = m["$ref"].rsplit("/", 1)[-1]
            props = schemas[target].get("properties", {})
            if discriminator not in props:
                raise ApidogError(f"Schema '{target}' has no property '{discriminator}'")
            enum = props[discriminator].get("enum")
            key = str(enum[0]) if enum and len(enum) == 1 else target
            mapping[key] = m["$ref"]
        sch["discriminator"] = {"propertyName": discriminator, "mapping": mapping}
    if description:
        sch["description"] = description
    schemas[name] = sch
    return sch


def _object_target(spec: dict, name: str) -> dict:
    """The object a field edit applies to: the schema, or the inline object of an allOf."""
    sch = get(spec, name)
    if "allOf" in sch:
        inline = next((p for p in sch["allOf"] if "$ref" not in p), None)
        if inline is None:
            inline = {"type": "object", "properties": {}}
            sch["allOf"].append(inline)
        return inline
    if "oneOf" in sch or "anyOf" in sch or sch.get("type", "object") != "object":
        raise ApidogError(f"Schema '{name}' is not an object; edit its member schemas instead")
    return sch


def set_field(spec: dict, name: str, text: str) -> dict:
    """Add a field, or replace the one with the same name."""
    target = _object_target(spec, name)
    fname, fs, required = parse_field(text)
    target.setdefault("properties", {})[fname] = fs
    req = [r for r in target.get("required", []) if r != fname]
    if required:
        req.append(fname)
    if req:
        target["required"] = req
    else:
        target.pop("required", None)
    return fs


def remove_field(spec: dict, name: str, field: str):
    target = _object_target(spec, name)
    if field not in target.get("properties", {}):
        raise ApidogError(f"Schema '{name}' has no field '{field}'")
    del target["properties"][field]
    req = [r for r in target.get("required", []) if r != field]
    if req:
        target["required"] = req
    else:
        target.pop("required", None)


def remove(spec: dict, name: str, force: bool = False):
    get(spec, name)
    n = used_by(spec, name)
    if n and not force:
        raise ApidogError(f"Schema '{name}' is referenced {n} time(s); use --force to remove anyway")
    del spec["components"]["schemas"][name]
