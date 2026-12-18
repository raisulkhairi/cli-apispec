"""Check a JSON value against an OpenAPI 3.0 schema (the subset specs actually use).
Returns a list of 'path: problem' strings; empty means it conforms."""

import re

_FORMATS = {
    "email": r"[^@\s]+@[^@\s]+\.[^@\s]+",
    "uuid": r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
    "date": r"\d{4}-\d{2}-\d{2}",
    "date-time": r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?",
    "ipv4": r"(\d{1,3}\.){3}\d{1,3}",
    "uri": r"[a-zA-Z][a-zA-Z0-9+.-]*:\S+",
}


def resolve(spec: dict, schema):
    """Follow $ref chains inside the spec; unresolvable refs give {}."""
    seen = set()
    while isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        if ref in seen or not ref.startswith("#/"):
            return {}
        seen.add(ref)
        node = spec
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or part not in node:
                return {}
            node = node[part]
        schema = node
    return schema if isinstance(schema, dict) else {}


def _type_ok(value, typ) -> bool:
    if typ == "object":
        return isinstance(value, dict)
    if typ == "array":
        return isinstance(value, list)
    if typ == "string":
        return isinstance(value, str)
    if typ == "boolean":
        return isinstance(value, bool)
    if typ == "integer":
        return isinstance(value, int) and not isinstance(value, bool) or \
            isinstance(value, float) and value.is_integer()
    if typ == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return True


def check(spec: dict, schema, value, where: str = "$", depth: int = 0) -> list:
    if depth > 40:
        return []
    schema = resolve(spec, schema)
    if not schema:
        return []
    errors = []
    if value is None:
        if schema.get("nullable") or schema.get("type") is None and not schema.get("properties"):
            return []
        return [f"{where}: is null but not nullable"]
    for sub in schema.get("allOf", []):
        errors += check(spec, sub, value, where, depth + 1)
    for key in ("oneOf", "anyOf"):
        options = schema.get(key)
        if options:
            passing = [o for o in options if not check(spec, o, value, where, depth + 1)]
            if not passing:
                errors.append(f"{where}: matches none of {key}")
            elif key == "oneOf" and len(passing) > 1 and not schema.get("discriminator"):
                errors.append(f"{where}: matches {len(passing)} oneOf options (expected 1)")
    typ = schema.get("type")
    if typ is None and "properties" in schema:
        typ = "object"
    if typ and not _type_ok(value, typ):
        return errors + [f"{where}: expected {typ}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {value!r} not in enum {schema['enum']}")
    if isinstance(value, str) and typ in (None, "string"):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{where}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{where}: longer than {schema['maxLength']}")
        if "pattern" in schema:
            try:
                if not re.search(schema["pattern"], value):
                    errors.append(f"{where}: does not match pattern {schema['pattern']}")
            except re.error:
                pass
        fmt = _FORMATS.get(schema.get("format", ""))
        if fmt and not re.fullmatch(fmt, value):
            errors.append(f"{where}: not a valid {schema['format']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{where}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{where}: above maximum {schema['maximum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{where}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{where}: more than {schema['maxItems']} items")
        items = schema.get("items")
        if items:
            for i, v in enumerate(value):
                errors += check(spec, items, v, f"{where}[{i}]", depth + 1)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{where}.{name}: required but missing")
        for name, v in value.items():
            if name in props:
                errors += check(spec, props[name], v, f"{where}.{name}", depth + 1)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{where}.{name}: unexpected property")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors += check(spec, schema["additionalProperties"], v,
                                f"{where}.{name}", depth + 1)
    return errors
