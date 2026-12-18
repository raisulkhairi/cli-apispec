"""Environments (dev/staging/prod): base URL + variables, stored in the spec under
x-apispec-environments. Secrets and the active environment live next to the spec in
.apispec.local.json, which should stay out of git."""

import json
import os
import random
import re
import time
import uuid
from typing import Optional

from .spec import ApidogError

KEY = "x-apispec-environments"
LOCAL_FILE = ".apispec.local.json"


def _envs(spec: dict) -> dict:
    return spec.setdefault(KEY, {})


def _kv(pairs) -> dict:
    out = {}
    for p in pairs or ():
        k, eq, v = p.partition("=")
        if not eq or not k:
            raise ApidogError(f"Bad variable '{p}', expected key=value")
        out[k] = v
    return out


# ── local file (secrets + active env) ───────────────────────────────
def local_path(spec_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(spec_path)), LOCAL_FILE)


def load_local(spec_path: Optional[str]) -> dict:
    if not spec_path or not os.path.isfile(local_path(spec_path)):
        return {"active": {}, "secrets": {}}
    try:
        with open(local_path(spec_path), encoding="utf-8") as f:
            data = json.load(f)
    except ValueError as e:
        raise ApidogError(f"Cannot parse {local_path(spec_path)}: {e}")
    data.setdefault("active", {})
    data.setdefault("secrets", {})
    return data


def save_local(spec_path: str, data: dict):
    path = local_path(spec_path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def git_exposed(spec_path: str) -> bool:
    """True when the local file sits in a git work tree and is not ignored."""
    import subprocess
    path = local_path(spec_path)
    d = os.path.dirname(path)
    try:
        inside = subprocess.run(["git", "-C", d, "rev-parse", "--is-inside-work-tree"],
                                capture_output=True, text=True)
        if inside.returncode != 0:
            return False
        ignored = subprocess.run(["git", "-C", d, "check-ignore", "-q", path])
        return ignored.returncode != 0
    except (FileNotFoundError, OSError):
        return False


def _key(spec_path: str) -> str:
    return os.path.basename(spec_path)


def active(spec_path: Optional[str]) -> Optional[str]:
    if not spec_path:
        return None
    return load_local(spec_path)["active"].get(_key(spec_path))


def use(spec: dict, spec_path: str, name: str):
    get(spec, name)
    data = load_local(spec_path)
    data["active"][_key(spec_path)] = name
    save_local(spec_path, data)


def set_secrets(spec_path: str, name: str, pairs) -> list:
    data = load_local(spec_path)
    bucket = data["secrets"].setdefault(_key(spec_path), {}).setdefault(name, {})
    bucket.update(_kv(pairs))
    save_local(spec_path, data)
    return sorted(bucket)


def secrets(spec_path: Optional[str], name: str) -> dict:
    if not spec_path:
        return {}
    return load_local(spec_path)["secrets"].get(_key(spec_path), {}).get(name, {})


# ── environments in the spec ─────────────────────────────────────────
def get(spec: dict, name: str) -> dict:
    env = spec.get(KEY, {}).get(name)
    if env is None:
        raise ApidogError(f"No such environment: {name} (see `env list`)")
    return env


def add(spec: dict, name: str, base_url: Optional[str], variables=(), force: bool = False,
        update: bool = False) -> dict:
    envs = _envs(spec)
    if name in envs and not (force or update):
        raise ApidogError(f"Environment exists: {name} (use --force to replace)")
    env = envs[name] if update and name in envs else {}
    if base_url:
        if not re.match(r"^https?://", base_url):
            raise ApidogError(f"Base URL must start with http:// or https://: {base_url}")
        env["baseUrl"] = base_url.rstrip("/")
    env.setdefault("variables", {}).update(_kv(variables))
    envs[name] = env
    return env


def remove(spec: dict, name: str):
    get(spec, name)
    del spec[KEY][name]
    if not spec[KEY]:
        del spec[KEY]


def list_envs(spec: dict, spec_path: Optional[str]) -> list:
    act = active(spec_path)
    return [{"name": n, "baseUrl": e.get("baseUrl", ""), "variables": sorted(e.get("variables", {})),
             "secrets": sorted(secrets(spec_path, n)), "active": n == act}
            for n, e in spec.get(KEY, {}).items()]


def resolve_context(spec: dict, spec_path: Optional[str], name: Optional[str],
                    extra: Optional[dict] = None) -> dict:
    """Variables for one run: env variables < secrets < extra (CLI --var / test vars).
    `baseUrl` is the env base URL, else the first server."""
    name = name or active(spec_path)
    ctx = {}
    servers = spec.get("servers") or []
    if servers and servers[0].get("url"):
        ctx["baseUrl"] = servers[0]["url"].rstrip("/")
    if name:
        env = get(spec, name)
        if env.get("baseUrl"):
            ctx["baseUrl"] = env["baseUrl"]
        ctx.update(env.get("variables", {}))
        ctx.update(secrets(spec_path, name))
    ctx.update(extra or {})
    ctx["__env__"] = name or ""
    return ctx


_DYNAMIC = {
    "$uuid": lambda: str(uuid.uuid4()),
    "$timestamp": lambda: str(int(time.time())),
    "$isoTimestamp": lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "$randomInt": lambda: str(random.randint(0, 1000)),
    "$randomEmail": lambda: f"user{random.randint(1000, 9999)}@example.com",
}
_VAR = re.compile(r"\{\{\s*([$\w.-]+)\s*\}\}")


def interpolate(value, ctx: dict, strict: bool = True):
    """Replace {{name}} in strings (recursively in dicts/lists). A string that is exactly
    one {{var}} takes the variable's own type, so numbers extracted in tests stay numbers."""
    if isinstance(value, dict):
        return {interpolate(k, ctx, strict): interpolate(v, ctx, strict) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate(v, ctx, strict) for v in value]
    if not isinstance(value, str):
        return value

    def lookup(name):
        if name in _DYNAMIC:
            return _DYNAMIC[name]()
        if name in ctx:
            return ctx[name]
        if strict:
            raise ApidogError(f"Unknown variable {{{{{name}}}}} (define it with "
                              "`env add --var`, `env secret` or --var)")
        return "{{" + name + "}}"

    whole = _VAR.fullmatch(value.strip()) if value.strip() == value else None
    if whole:
        return lookup(whole.group(1))
    return _VAR.sub(lambda m: str(lookup(m.group(1))), value)
