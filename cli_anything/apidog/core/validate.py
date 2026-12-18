"""Structural validation of an OpenAPI document (offline, no network)."""

import re

from .spec import iter_operations
from .schemas import used_by


def _walk_refs(node, found):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str):
                found.append(v)
            else:
                _walk_refs(v, found)
    elif isinstance(node, list):
        for v in node:
            _walk_refs(v, found)


def _resolve(spec: dict, ref: str) -> bool:
    if not ref.startswith("#/"):
        return True  # external refs are not checked
    node = spec
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def _arrays_without_items(node, where, out):
    if isinstance(node, dict):
        if node.get("type") == "array" and "items" not in node:
            out.append(where or "#")
        for k, v in node.items():
            if k not in ("example", "examples", "default", "enum"):  # data, not schemas
                _arrays_without_items(v, f"{where}/{k}", out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _arrays_without_items(v, f"{where}/{i}", out)


def validate(spec: dict) -> dict:
    errors, warnings = [], []
    if "swagger" in spec and "openapi" not in spec:
        errors.append(f"Swagger {spec.get('swagger')} document: only OpenAPI 3.x is supported "
                      "(convert it first, e.g. import into Apidog and export as OpenAPI 3)")
    elif not str(spec.get("openapi", "")).startswith("3."):
        errors.append("Missing or unsupported 'openapi' version (expected 3.x)")
    info = spec.get("info", {})
    for key in ("title", "version"):
        if not info.get(key):
            errors.append(f"info.{key} is missing")

    seen_ids = {}
    for method, path, op in iter_operations(spec):
        where = f"{method} {path}"
        if not path.startswith("/"):
            errors.append(f"{where}: path must start with '/'")
        if not op.get("responses"):
            errors.append(f"{where}: no responses defined")
        declared = {p.get("name") for p in op.get("parameters", [])
                    if isinstance(p, dict) and p.get("in") == "path"}
        declared |= {p.get("name") for p in spec["paths"][path].get("parameters", [])
                     if isinstance(p, dict) and p.get("in") == "path"}
        for name in re.findall(r"\{([^}]+)\}", path):
            if name not in declared:
                errors.append(f"{where}: path parameter '{name}' is not declared")
        for p in op.get("parameters", []):
            if isinstance(p, dict) and p.get("in") == "path" and not p.get("required"):
                errors.append(f"{where}: path parameter '{p.get('name')}' must be required")
        oid = op.get("operationId")
        if oid:
            if oid in seen_ids:
                errors.append(f"{where}: duplicate operationId '{oid}' (also {seen_ids[oid]})")
            seen_ids[oid] = where
        else:
            warnings.append(f"{where}: no operationId")
        if not op.get("summary") and not op.get("description"):
            warnings.append(f"{where}: no summary/description")

    refs = []
    _walk_refs(spec, refs)
    for r in sorted(set(refs)):
        if not _resolve(spec, r):
            errors.append(f"Unresolved $ref: {r}")

    bad_arrays = []
    _arrays_without_items(spec.get("paths", {}), "#/paths", bad_arrays)
    _arrays_without_items(spec.get("components", {}), "#/components", bad_arrays)
    for where in bad_arrays:
        errors.append(f"{where}: array schema has no 'items'")

    schemes = spec.get("components", {}).get("securitySchemes", {})
    holders = [("global", spec)] + [(f"{m} {p}", op) for m, p, op in iter_operations(spec)]
    for where, holder in holders:
        for req in holder.get("security", []) or []:
            for name in req if isinstance(req, dict) else []:
                if name not in schemes:
                    errors.append(f"{where}: security scheme '{name}' is not defined")

    for method, path, op in iter_operations(spec):
        medias = list(op.get("requestBody", {}).get("content", {}).items())
        for code, r in op.get("responses", {}).items():
            medias += list((r.get("content") or {}).items()) if isinstance(r, dict) else []
        for ct, media in medias:
            if isinstance(media, dict) and "example" in media and "examples" in media:
                errors.append(f"{method} {path} {ct}: has both 'example' and 'examples'")

    for name in spec.get("components", {}).get("schemas", {}):
        if used_by(spec, name) == 0:
            warnings.append(f"Schema '{name}' is never referenced")

    return {"valid": not errors, "errors": errors, "warnings": warnings}
