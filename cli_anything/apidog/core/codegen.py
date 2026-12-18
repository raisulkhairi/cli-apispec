"""Client/server code generation through OpenAPI Generator (not bundled: it needs Java).
Looks for openapi-generator-cli / openapi-generator on PATH, else npx or docker on request."""

import os
import shutil
import subprocess
import tempfile
from typing import Optional

from .spec import ApidogError, dumps

COMMON = {
    "typescript-axios": "TypeScript client (axios)",
    "typescript-fetch": "TypeScript client (fetch)",
    "javascript": "JavaScript client",
    "python": "Python client",
    "java": "Java client",
    "kotlin": "Kotlin client",
    "go": "Go client",
    "dart-dio": "Dart/Flutter client",
    "swift5": "Swift client",
    "csharp": "C# client",
    "php": "PHP client",
    "nodejs-express-server": "Node.js Express server stub",
    "python-fastapi": "Python FastAPI server stub",
    "spring": "Java Spring server stub",
    "go-server": "Go server stub",
    "laravel": "PHP Laravel server stub",
}


def find_runner(use_npx: bool = False, use_docker: bool = False) -> Optional[list]:
    for name in ("openapi-generator-cli", "openapi-generator"):
        path = shutil.which(name)
        if path:
            return [path]
    if use_npx and shutil.which("npx"):
        return ["npx", "--yes", "@openapitools/openapi-generator-cli"]
    if use_docker and shutil.which("docker"):
        return ["docker", "run", "--rm", "-v", f"{os.getcwd()}:/local", "-w", "/local",
                "openapitools/openapi-generator-cli"]
    return None


HINT = ("OpenAPI Generator not found. Install one of:\n"
        "  npm i -g @openapitools/openapi-generator-cli   (needs Java 11+)\n"
        "  brew install openapi-generator\n"
        "or rerun with --npx (downloads it, needs Java) or --docker.")


def generate(spec: dict, generator: str, output: str, props=(), use_npx: bool = False,
             use_docker: bool = False, dry_run: bool = False) -> dict:
    runner = find_runner(use_npx, use_docker)
    if runner is None:
        raise ApidogError(HINT)
    docker = runner[0] == "docker"
    tmpdir = os.getcwd() if docker else None
    fd, spec_file = tempfile.mkstemp(prefix=".apispec-codegen-", suffix=".json", dir=tmpdir)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(dumps(spec))
    try:
        in_path = os.path.relpath(spec_file) if docker else spec_file
        out_path = os.path.relpath(output) if docker else os.path.abspath(output)
        if docker and out_path.startswith(".."):
            raise ApidogError("With --docker the output folder must be inside the current folder")
        cmd = runner + ["generate", "-i", in_path, "-g", generator, "-o", out_path]
        if props:
            cmd += ["--additional-properties", ",".join(props)]
        if dry_run:
            return {"command": cmd, "ran": False}
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout).strip().splitlines()[-15:]
            raise ApidogError("openapi-generator failed:\n" + "\n".join(tail))
        return {"command": cmd, "ran": True, "output": os.path.abspath(output)}
    finally:
        os.unlink(spec_file)
