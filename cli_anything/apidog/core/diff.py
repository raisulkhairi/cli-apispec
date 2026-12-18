"""Compare two OpenAPI specs and flag breaking changes for existing clients.

Request side (what clients send) breaks when it gets stricter: new required params or
fields, removed enum values, narrower types/limits. Response side (what clients read)
breaks when it gets looser or loses data: removed fields, fields no longer required,
newly nullable, changed types. Removed endpoints and 2xx responses always break."""

import os
import re
import subprocess

from .check import resolve
from .spec import ApidogError, iter_operations, load


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _ops(spec: dict) -> dict:
    return {(m, _norm(p)): (p, op) for m, p, op in iter_operations(spec)}


class _Diff:
    def __init__(self, old: dict, new: dict):
        self.old, self.new, self.changes = old, new, []

    def add(self, breaking: bool, kind: str, where: str, message: str):
        self.changes.append({"breaking": breaking, "kind": kind, "where": where, "message": message})

    # ── schemas ──────────────────────────────────────────────────────
    def schema(self, a, b, side: str, where: str, depth: int = 0, seen=frozenset()):
        """side = 'request' or 'response'."""
        if depth > 25:
            return
        key = (id(a), id(b))
        if key in seen:
            return
        seen = seen | {key}
        a, b = resolve(self.old, a or {}), resolve(self.new, b or {})
        req = side == "request"
        ta = a.get("type") or ("object" if "properties" in a else None)
        tb = b.get("type") or ("object" if "properties" in b else None)
        if ta and tb and ta != tb:
            widened = req and ta == "integer" and tb == "number" or \
                not req and ta == "number" and tb == "integer"
            self.add(not widened, "changed", where, f"type {ta} -> {tb}")
            return
        if a.get("nullable") != b.get("nullable"):
            now = bool(b.get("nullable"))
            self.add(not req and now or req and not now, "changed", where,
                     "now nullable" if now else "no longer nullable")
        ea, eb = a.get("enum"), b.get("enum")
        if ea is not None or eb is not None:
            removed = [v for v in (ea or []) if eb is not None and v not in eb]
            added = [v for v in (eb or []) if ea is not None and v not in ea]
            if ea is None and eb is not None and req:
                self.add(True, "changed", where, f"now restricted to enum {eb}")
            if removed:
                self.add(req, "changed", where, f"enum values removed: {removed}")
            if added:
                self.add(not req, "changed", where, f"enum values added: {added}")
        for lo, hi in (("minLength", "maxLength"), ("minimum", "maximum"), ("minItems", "maxItems")):
            for k, tighter in ((lo, lambda x, y: y > x), (hi, lambda x, y: y < x)):
                va, vb = a.get(k), b.get(k)
                if va == vb:
                    continue
                if req and vb is not None and (va is None or tighter(va, vb)):
                    self.add(True, "changed", where, f"{k} {va} -> {vb} (stricter)")
                elif not req and va is not None and (vb is None or tighter(vb, va)):
                    self.add(True, "changed", where, f"{k} {va} -> {vb} (looser)")
                else:
                    self.add(False, "changed", where, f"{k} {va} -> {vb}")
        if a.get("pattern") != b.get("pattern") and b.get("pattern"):
            self.add(req, "changed", where, f"pattern -> {b['pattern']}")
        if a.get("format") != b.get("format") and a.get("format") and b.get("format"):
            self.add(True, "changed", where, f"format {a['format']} -> {b['format']}")
        if ta == "array" or tb == "array":
            self.schema(a.get("items"), b.get("items"), side, f"{where}[]", depth + 1, seen)
        pa, pb = a.get("properties", {}), b.get("properties", {})
        ra, rb = set(a.get("required", [])), set(b.get("required", []))
        for name in pa.keys() | pb.keys():
            w = f"{where}.{name}"
            if name not in pb:
                self.add(not req, "removed", w, "field removed")
            elif name not in pa:
                self.add(req and name in rb, "added", w,
                         "required field added" if name in rb else "field added")
            else:
                if req and name in rb and name not in ra:
                    self.add(True, "changed", w, "now required")
                elif not req and name in ra and name not in rb:
                    self.add(True, "changed", w, "no longer required (may be absent)")
                elif name in ra and name not in rb or name in rb and name not in ra:
                    self.add(False, "changed", w,
                             "now required" if name in rb else "no longer required")
                self.schema(pa[name], pb[name], side, w, depth + 1, seen)
        for comb in ("oneOf", "anyOf"):
            la, lb = len(a.get(comb, [])), len(b.get(comb, []))
            if la != lb:
                self.add(req and lb < la or not req and lb > la, "changed", where,
                         f"{comb} options {la} -> {lb}")

    # ── operations ───────────────────────────────────────────────────
    def operation(self, label: str, a: dict, b: dict):
        def params(op, spec):
            out = {}
            for p in op.get("parameters", []):
                p = resolve(spec, p)
                if p.get("name"):
                    out[(p.get("in"), p["name"])] = p
            return out
        pa, pb = params(a, self.old), params(b, self.new)
        for key in pa.keys() | pb.keys():
            loc, name = key
            w = f"{label} {loc} param '{name}'"
            if loc == "path":
                if key in pa and key in pb:
                    self.schema(pa[key].get("schema"), pb[key].get("schema"), "request", w)
                continue  # path renames are matched positionally by _norm
            if key not in pb:
                self.add(False, "removed", w, "parameter removed")
            elif key not in pa:
                req = bool(pb[key].get("required"))
                self.add(req, "added", w, "required parameter added" if req else "parameter added")
            else:
                if pb[key].get("required") and not pa[key].get("required"):
                    self.add(True, "changed", w, "now required")
                self.schema(pa[key].get("schema"), pb[key].get("schema"), "request", w)
        ba, bb = resolve(self.old, a.get("requestBody") or {}), resolve(self.new, b.get("requestBody") or {})
        if bb and not ba:
            self.add(bool(bb.get("required")), "added", f"{label} body", "request body added")
        elif ba and not bb:
            self.add(False, "removed", f"{label} body", "request body removed")
        elif ba and bb:
            if bb.get("required") and not ba.get("required"):
                self.add(True, "changed", f"{label} body", "request body now required")
            ca, cb = ba.get("content", {}), bb.get("content", {})
            for ct in ca:
                if ct not in cb:
                    self.add(True, "removed", f"{label} body", f"content type {ct} no longer accepted")
                else:
                    self.schema(ca[ct].get("schema"), cb[ct].get("schema"), "request",
                                f"{label} body $")
        resa, resb = a.get("responses", {}), b.get("responses", {})
        for code in resa.keys() | resb.keys():
            w = f"{label} response {code}"
            if code not in resb:
                self.add(str(code).startswith("2"), "removed", w, "response removed")
            elif code not in resa:
                self.add(False, "added", w, "response added")
            else:
                ca = resolve(self.old, resa[code]).get("content", {})
                cb = resolve(self.new, resb[code]).get("content", {})
                for ct in ca.keys() & cb.keys():
                    self.schema(ca[ct].get("schema"), cb[ct].get("schema"), "response", f"{w} $")
                for ct in ca.keys() - cb.keys():
                    self.add(True, "removed", w, f"content type {ct} removed")
        sa = a.get("security", self.old.get("security", []))
        sb = b.get("security", self.new.get("security", []))
        if sa != sb:
            self.add(bool(sb) and sa != sb, "changed", f"{label} security",
                     f"security {sa or 'none'} -> {sb or 'none'}")
        if b.get("deprecated") and not a.get("deprecated"):
            self.add(False, "changed", label, "deprecated")

    def run(self) -> list:
        oa, ob = _ops(self.old), _ops(self.new)
        for key in sorted(oa.keys() | ob.keys()):
            method = key[0]
            if key not in ob:
                self.add(True, "removed", f"{method} {oa[key][0]}", "endpoint removed")
            elif key not in oa:
                self.add(False, "added", f"{method} {ob[key][0]}", "endpoint added")
            else:
                self.operation(f"{method} {ob[key][0]}", oa[key][1], ob[key][1])
        sa = self.old.get("components", {}).get("securitySchemes", {})
        sb = self.new.get("components", {}).get("securitySchemes", {})
        for name in sa.keys() & sb.keys():
            if sa[name] != sb[name]:
                self.add(True, "changed", f"securityScheme {name}", "scheme changed")
        return self.changes


def diff(old: dict, new: dict) -> dict:
    changes = _Diff(old, new).run()
    breaking = [c for c in changes if c["breaking"]]
    return {"breaking": len(breaking), "total": len(changes),
            "old_version": old.get("info", {}).get("version"),
            "new_version": new.get("info", {}).get("version"),
            "changes": sorted(changes, key=lambda c: (not c["breaking"], c["where"]))}


def load_git(rev: str, path: str) -> dict:
    """Spec file as it was at git revision REV (e.g. main, HEAD~1, v1.2.0)."""
    path = os.path.abspath(path)
    d = os.path.dirname(path)
    try:
        top = subprocess.run(["git", "-C", d, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True).stdout.strip()
        rel = os.path.relpath(path, top).replace(os.sep, "/")
        text = subprocess.run(["git", "-C", top, "show", f"{rev}:{rel}"],
                              capture_output=True, text=True, check=True).stdout
    except FileNotFoundError:
        raise ApidogError("git is not installed")
    except subprocess.CalledProcessError as e:
        raise ApidogError(f"git: {e.stderr.strip() or e}")
    import tempfile
    suffix = os.path.splitext(path)[1] or ".json"
    with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8") as f:
        f.write(text)
        tmp = f.name
    try:
        return load(tmp)
    finally:
        os.unlink(tmp)


def to_markdown(result: dict) -> str:
    lines = [f"## API changes ({result['old_version']} -> {result['new_version']})", ""]
    if not result["changes"]:
        return "\n".join(lines + ["No changes.", ""])
    lines.append(f"**{result['breaking']} breaking** of {result['total']} change(s).")
    lines.append("")
    lines += ["| | Where | Change |", "|---|---|---|"]
    for c in result["changes"]:
        mark = "BREAKING" if c["breaking"] else c["kind"]
        lines.append(f"| {mark} | `{c['where']}` | {c['message']} |")
    return "\n".join(lines) + "\n"
