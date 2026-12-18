"""Spec file + session handling. A project is a local OpenAPI 3.x file (JSON/YAML),
the same format Apidog imports and exports."""

import copy
import json
import os
import tempfile
from typing import Optional

HTTP_METHODS = ["get", "put", "post", "delete", "options", "head", "patch", "trace"]


class ApidogError(Exception):
    pass


def new_spec(title: str, version: str = "1.0.0", server: Optional[str] = None,
             description: str = "") -> dict:
    spec = {
        "openapi": "3.0.3",
        "info": {"title": title, "version": version},
        "paths": {},
        "components": {"schemas": {}},
    }
    if description:
        spec["info"]["description"] = description
    if server:
        spec["servers"] = [{"url": server}]
    return spec


def _is_yaml(path: str) -> bool:
    return path.lower().endswith((".yaml", ".yml"))


def load(path: str) -> dict:
    if not os.path.isfile(path):
        raise ApidogError(f"File not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    try:
        if _is_yaml(path):
            import yaml
            data = yaml.safe_load(text)
        else:
            data = json.loads(text)
    except Exception as e:
        raise ApidogError(f"Cannot parse {path}: {e}")
    if not isinstance(data, dict) or "openapi" not in data and "swagger" not in data:
        raise ApidogError(f"{path} is not an OpenAPI/Swagger document")
    data.setdefault("paths", {})
    return data


def dumps(spec: dict, yaml_format: bool = False) -> str:
    if yaml_format:
        import yaml
        return yaml.safe_dump(spec, sort_keys=False, allow_unicode=True)
    return json.dumps(spec, indent=2, ensure_ascii=False) + "\n"


def save(spec: dict, path: str) -> str:
    """Atomic write (temp file + rename) so a crash never truncates the spec."""
    path = os.path.abspath(path)
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".apidog-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(dumps(spec, _is_yaml(path)))
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


class Session:
    """Holds the open spec in memory with undo/redo; every mutation autosaves."""

    def __init__(self):
        self.path: Optional[str] = None
        self.spec: Optional[dict] = None
        self._undo: list = []
        self._redo: list = []
        self.history: list = []
        self.missing: Optional[str] = None  # -p pointed at a file that does not exist yet

    def open(self, path: str):
        self.spec = load(path)
        self.path = os.path.abspath(path)
        self._undo, self._redo, self.history = [], [], []

    def create(self, spec: dict, path: str):
        self.spec = spec
        self.path = os.path.abspath(path)
        self._undo, self._redo, self.history = [], [], []
        self.missing = None
        save(self.spec, self.path)

    def require(self) -> dict:
        if self.spec is None:
            if self.missing:
                raise ApidogError(f"File not found: {self.missing} "
                                  "(create it with `project new` or `import-postman`)")
            raise ApidogError("No project open. Use --project FILE or `project open FILE`.")
        return self.spec

    def snapshot(self):
        self._undo.append(copy.deepcopy(self.require()))
        self._redo.clear()

    def commit(self, description: str):
        save(self.require(), self.path)
        self.history.append(description)

    def undo(self) -> str:
        if not self._undo:
            raise ApidogError("Nothing to undo")
        self._redo.append(copy.deepcopy(self.spec))
        self.spec = self._undo.pop()
        save(self.spec, self.path)
        return self.history.pop() if self.history else ""

    def redo(self):
        if not self._redo:
            raise ApidogError("Nothing to redo")
        self._undo.append(copy.deepcopy(self.spec))
        self.spec = self._redo.pop()
        save(self.spec, self.path)


def iter_operations(spec: dict):
    for path, item in spec.get("paths", {}).items():
        if not isinstance(item, dict):
            continue
        for method in HTTP_METHODS:
            if method in item and isinstance(item[method], dict):
                yield method.upper(), path, item[method]


def summary(spec: dict) -> dict:
    ops = list(iter_operations(spec))
    tags = sorted({t for _, _, o in ops for t in o.get("tags", [])})
    return {
        "title": spec.get("info", {}).get("title"),
        "version": spec.get("info", {}).get("version"),
        "openapi": spec.get("openapi") or spec.get("swagger"),
        "servers": [s.get("url") for s in spec.get("servers", [])],
        "paths": len(spec.get("paths", {})),
        "operations": len(ops),
        "schemas": len(spec.get("components", {}).get("schemas", {})),
        "tags": tags,
    }
