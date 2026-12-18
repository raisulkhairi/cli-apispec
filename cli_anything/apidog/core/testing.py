"""API test scenarios: ordered steps against a real (or mock) server, with assertions,
variable extraction between steps, schema checks against the spec and JUnit output.

Scenario file (YAML or JSON):

    name: Pet flow
    env: dev                       # optional; CLI --env wins
    variables: {petName: Rex}
    steps:
      - name: create pet
        request: POST /pets        # or {method, path, params, query, headers, body, form}
        body: {name: "{{petName}}"}
        expect:
          status: 201              # or [200, 201]
          schema: true             # response must match the spec
          time_ms: {lt: 2000}
          headers: {Content-Type: {contains: json}}
          body:
            $.name: Rex            # bare value = eq
            $.id: {exists: true}
        extract: {petId: $.id}
      - name: get it
        request: GET /pets/{{petId}}
"""

import json
import os
import re
import time
from typing import Optional
from xml.sax.saxutils import escape

from . import envs, http
from .spec import ApidogError, iter_operations

_MISSING = object()


# ── JSONPath subset: $, .key, ['key'], [0], [-1], [*], .length ────────
def _tokens(path: str) -> list:
    if path in ("$", ""):
        return []
    if not path.startswith("$"):
        raise ApidogError(f"JSONPath must start with $: {path}")
    out, pos, rest = [], 0, path[1:]
    token = re.compile(r"\.([A-Za-z_$][\w$-]*)|\.\*|\[(-?\d+|\*)\]|\[['\"]([^'\"]+)['\"]\]")
    while pos < len(rest):
        m = token.match(rest, pos)
        if not m:
            raise ApidogError(f"Bad JSONPath: {path}")
        name, idx, quoted = m.groups()
        if name is not None:
            out.append(name)
        elif quoted is not None:
            out.append(quoted)
        elif idx is None or idx == "*":
            out.append("*")
        else:
            out.append(int(idx))
        pos = m.end()
    return out


def jsonpath(data, path: str):
    """Value at path, or _MISSING. [*] maps over a list and returns a list."""
    nodes, many = [data], False
    for tok in _tokens(path):
        nxt = []
        for node in nodes:
            if tok == "*":
                many = True
                if isinstance(node, list):
                    nxt.extend(node)
                elif isinstance(node, dict):
                    nxt.extend(node.values())
            elif tok == "length" and isinstance(node, (list, str, dict)) and \
                    not (isinstance(node, dict) and "length" in node):
                nxt.append(len(node))
            elif isinstance(tok, int) and isinstance(node, list):
                if -len(node) <= tok < len(node):
                    nxt.append(node[tok])
            elif isinstance(tok, str) and isinstance(node, dict) and tok in node:
                nxt.append(node[tok])
        nodes = nxt
        if not nodes and not many:
            return _MISSING
    if many:
        return nodes
    return nodes[0] if nodes else _MISSING


# ── assertions ───────────────────────────────────────────────────────
_TYPES = {"string": str, "number": (int, float), "integer": int, "boolean": bool,
          "array": list, "object": dict, "null": type(None)}


def _num(v):
    if isinstance(v, bool):
        raise TypeError
    return float(v)


def assert_value(actual, rule, label: str) -> list:
    """Rule is a bare value (equality) or {op: arg, ...}. Returns failure messages."""
    if not isinstance(rule, dict) or not rule or not set(rule) <= set(_OPS):
        rule = {"eq": rule}
    fails = []
    for op, arg in rule.items():
        try:
            ok = _OPS[op](actual, arg)
        except (TypeError, ValueError, re.error):
            ok = False
        if not ok:
            shown = "<missing>" if actual is _MISSING else json.dumps(actual, default=str)[:200]
            fails.append(f"{label}: expected {op} {json.dumps(arg, default=str)}, got {shown}")
    return fails


def _type_is(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


_OPS = {
    "eq": lambda a, b: a is not _MISSING and a == b,
    "ne": lambda a, b: a != b,
    "exists": lambda a, b: (a is not _MISSING) == bool(b),
    "gt": lambda a, b: _num(a) > _num(b),
    "gte": lambda a, b: _num(a) >= _num(b),
    "lt": lambda a, b: _num(a) < _num(b),
    "lte": lambda a, b: _num(a) <= _num(b),
    "contains": lambda a, b: b in a if isinstance(a, (str, list, dict)) else False,
    "in": lambda a, b: a in b,
    "matches": lambda a, b: isinstance(a, str) and re.search(b, a) is not None,
    "type": lambda a, b: a is not _MISSING and _type_is(a, b),
    "len": lambda a, b: len(a) == b,
    "empty": lambda a, b: (len(a) == 0) == bool(b),
}


# ── scenario loading ─────────────────────────────────────────────────
def load(path: str) -> dict:
    if not os.path.isfile(path):
        raise ApidogError(f"Test file not found: {path}")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        if path.lower().endswith((".yaml", ".yml")):
            import yaml
            data = yaml.safe_load(text)
        else:
            data = json.loads(text)
    except Exception as e:
        raise ApidogError(f"Cannot parse {path}: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list) or not data["steps"]:
        raise ApidogError(f"{path}: needs a non-empty 'steps' list")
    return data


def _request_of(step: dict) -> dict:
    req = step.get("request")
    if isinstance(req, str):
        method, _, path = req.strip().partition(" ")
        req = {"method": method, "path": path.strip()}
    if not isinstance(req, dict) or not req.get("method") or not req.get("path"):
        raise ApidogError(f"Step '{step.get('name', '?')}': request needs method and path "
                          "(e.g. 'GET /pets')")
    req = dict(req)
    for key in ("params", "query", "headers", "body", "form"):
        if key in step and key not in req:
            req[key] = step[key]
    return req


# ── running ──────────────────────────────────────────────────────────
def run_step(spec: dict, step: dict, ctx: dict, base_url: Optional[str], timeout: float) -> dict:
    name = step.get("name") or "step"
    req = _request_of(step)
    expect = step.get("expect") or {}
    result = {"name": name, "passed": False, "failures": [], "request": None, "status": None}
    start = time.perf_counter()
    try:
        prepared = http.build(spec, req["method"], req["path"], ctx,
                              path_params=req.get("params"), query=req.get("query"),
                              headers=req.get("headers"), body=req.get("body"),
                              form=req.get("form"), base_url=base_url,
                              auth=step.get("auth", True))
        result["request"] = f"{prepared['method']} {prepared['url']}"
        resp = http.execute(prepared, timeout)
    except ApidogError as e:
        result["failures"].append(str(e))
        result["time_ms"] = round((time.perf_counter() - start) * 1000, 1)
        return result
    result.update(status=resp["status"], time_ms=resp["time_ms"])
    fails = result["failures"]

    want = expect.get("status")
    if want is None:
        if not 200 <= resp["status"] < 400:
            fails.append(f"status: expected 2xx/3xx, got {resp['status']}")
    elif resp["status"] not in (want if isinstance(want, list) else [want]):
        fails.append(f"status: expected {want}, got {resp['status']}")
    if expect.get("schema"):
        c = http.verify(spec, prepared["operation"], resp)
        if not c["documented"]:
            fails.append(f"schema: {req['method'].upper()} {req['path']} is not in the spec")
        elif not c["status_documented"]:
            fails.append(f"schema: status {resp['status']} is not documented")
        fails.extend(f"schema: {e}" for e in c["errors"])
    if "time_ms" in expect:
        fails += assert_value(resp["time_ms"], expect["time_ms"], "time_ms")
    lowered = {k.lower(): v for k, v in resp["headers"].items()}
    for hname, rule in (expect.get("headers") or {}).items():
        fails += assert_value(lowered.get(hname.lower(), _MISSING), rule, f"header {hname}")
    body_rules = expect.get("body")
    if isinstance(body_rules, dict) and all(str(k).startswith("$") for k in body_rules):
        for path, rule in body_rules.items():
            fails += assert_value(jsonpath(resp["body"], path),
                                  envs.interpolate(rule, ctx, strict=False), path)
    elif body_rules is not None:
        fails += assert_value(resp["body"], envs.interpolate(body_rules, ctx, strict=False), "body")

    for var, path in (step.get("extract") or {}).items():
        if isinstance(path, str) and path.lower().startswith("header:"):
            value = lowered.get(path[7:].strip().lower(), _MISSING)
        elif path == "status":
            value = resp["status"]
        else:
            value = jsonpath(resp["body"], path)
        if value is _MISSING:
            fails.append(f"extract {var}: nothing at {path}")
        else:
            ctx[var] = value
    result["passed"] = not fails
    if fails:
        result["response"] = resp["body"] if not isinstance(resp["body"], str) \
            else resp["body"][:500]
    return result


def run(spec: dict, spec_path: Optional[str], scenario: dict, env: Optional[str] = None,
        variables: Optional[dict] = None, base_url: Optional[str] = None,
        timeout: float = 30.0, bail: bool = False) -> dict:
    ctx = envs.resolve_context(spec, spec_path, env or scenario.get("env"))
    ctx.update(envs.interpolate(scenario.get("variables") or {}, ctx, strict=False))
    ctx.update(variables or {})
    results, start = [], time.perf_counter()
    for step in scenario["steps"]:
        if not isinstance(step, dict):
            raise ApidogError("Each step must be a mapping")
        if step.get("skip"):
            results.append({"name": step.get("name", "step"), "skipped": True, "passed": True,
                            "failures": []})
            continue
        results.append(run_step(spec, step, ctx, base_url, timeout))
        if bail and not results[-1]["passed"]:
            break
    failed = sum(1 for r in results if not r["passed"])
    return {"name": scenario.get("name", "scenario"), "env": ctx["__env__"] or None,
            "passed": failed == 0, "total": len(scenario["steps"]), "ran": len(results),
            "failed": failed, "time_ms": round((time.perf_counter() - start) * 1000, 1),
            "steps": results}


def junit(reports: list) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<testsuites>"]
    for rep in reports:
        lines.append(f'  <testsuite name="{escape(rep["name"])}" tests="{rep["ran"]}" '
                     f'failures="{rep["failed"]}" time="{rep["time_ms"] / 1000:.3f}">')
        for st in rep["steps"]:
            lines.append(f'    <testcase name="{escape(st["name"])}" '
                         f'time="{st.get("time_ms", 0) / 1000:.3f}">')
            if st.get("skipped"):
                lines.append("      <skipped/>")
            elif not st["passed"]:
                msg = "\n".join(st["failures"])
                lines.append(f'      <failure message="{escape(st["failures"][0], {chr(34): "&quot;"})}">'
                             f"{escape(msg)}</failure>")
            lines.append("    </testcase>")
        lines.append("  </testsuite>")
    lines.append("</testsuites>")
    return "\n".join(lines) + "\n"


def scaffold(spec: dict) -> dict:
    """A starter scenario: one step per operation, expecting its first 2xx response
    and schema conformance. Path params become {{name}} variables to fill in."""
    from .mock import sample_from_schema
    steps, variables = [], {}
    for method, path, op in iter_operations(spec):
        code = next((c for c in op.get("responses", {}) if c.startswith("2")), None)
        step = {"name": op.get("summary") or f"{method} {path}",
                "request": f"{method} " + re.sub(r"\{([^}]+)\}", r"{{\1}}", path),
                "expect": {"status": int(code) if code and code.isdigit() else 200,
                           "schema": True}}
        for name in re.findall(r"\{([^}]+)\}", path):
            variables.setdefault(name, "CHANGE_ME")
        content = op.get("requestBody", {}).get("content", {}).get("application/json")
        if content:
            step["body"] = content.get("example", sample_from_schema(spec, content.get("schema", {})))
        steps.append(step)
    if not steps:
        raise ApidogError("The spec has no endpoints to scaffold tests from")
    return {"name": spec.get("info", {}).get("title", "API") + " smoke test",
            "variables": variables, "steps": steps}
