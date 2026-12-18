#!/usr/bin/env python3
"""Apidog CLI: offline API design on local OpenAPI files (what Apidog imports/exports).

    cli-anything-apidog project new -o api.json --title "Pet API"
    cli-anything-apidog -p api.json schema add Pet -f id:integer:required -f name:string
    cli-anything-apidog -p api.json endpoint add GET /pets/{id} -r 200:OK:Pet
    cli-anything-apidog -p api.json validate
    cli-anything-apidog -p api.json export postman -o pets.postman.json
    cli-anything-apidog -p api.json mock serve --port 4010
    cli-anything-apidog            # REPL
"""

import json
import os
import shlex
import sys

import click

from cli_anything.apidog.core import convert, endpoints, mock, schemas, spec as spec_mod
from cli_anything.apidog.core.spec import ApidogError, Session
from cli_anything.apidog.core.validate import validate as run_validate

_session = Session()
_json = False
_repl = False


def out(data, message: str = ""):
    if _json:
        click.echo(json.dumps(data, indent=2, default=str))
        return
    if message:
        click.echo(message)
    if isinstance(data, dict):
        for k, v in data.items():
            click.echo(f"  {k}: {v}")
    elif isinstance(data, list):
        for row in data:
            click.echo("  " + (" ".join(str(v) for v in row.values()) if isinstance(row, dict) else str(row)))


def handle(fn):
    """Turn ApidogError into a clean message + exit code (never in REPL mode)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except ApidogError as e:
            if _json:
                click.echo(json.dumps({"error": str(e)}))
            else:
                click.echo(f"Error: {e}", err=True)
            if _repl:
                return
            sys.exit(1)
    return wrapper


def mutate(description: str, fn):
    """snapshot -> apply -> autosave. Rolls back the in-memory spec on failure."""
    _session.require()
    _session.snapshot()
    try:
        result = fn(_session.spec)
    except Exception:
        _session.spec = _session._undo.pop()
        raise
    _session.commit(description)
    return result


@click.group(invoke_without_command=True)
@click.option("--json", "json_flag", is_flag=True, help="Machine-readable JSON output")
@click.option("-p", "--project", "project", type=click.Path(), help="OpenAPI file (.json/.yaml)")
@click.pass_context
def cli(ctx, json_flag, project):
    """Offline Apidog-style API design on local OpenAPI files."""
    global _json
    _json = json_flag
    if project and not os.path.exists(project):
        _session.missing = project  # fine for `project new` / `import-postman`
    elif project:
        try:
            _session.open(project)
        except ApidogError as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ── project ──────────────────────────────────────────────────────────
@cli.group()
def project():
    """Create, open and inspect the API project file."""


@project.command("new")
@click.option("-o", "--output", type=click.Path(), help="Defaults to the -p file")
@click.option("--title", required=True)
@click.option("--version", "ver", default="1.0.0")
@click.option("--server", help="Base URL, e.g. http://localhost:3000")
@click.option("--description", default="")
@click.option("--force", is_flag=True, help="Overwrite existing file")
@handle
def project_new(output, title, ver, server, description, force):
    output = output or _session.missing or _session.path
    if not output:
        raise ApidogError("Give -o FILE (or -p FILE before the subcommand)")
    if os.path.exists(output) and not force:
        raise ApidogError(f"{output} exists (use --force to overwrite)")
    _session.create(spec_mod.new_spec(title, ver, server, description), output)
    out({"path": _session.path, **spec_mod.summary(_session.spec)}, f"Created {_session.path}")


@project.command("open")
@click.argument("path", type=click.Path())
@handle
def project_open(path):
    _session.open(path)
    out({"path": _session.path, **spec_mod.summary(_session.spec)}, f"Opened {_session.path}")


@project.command("info")
@handle
def project_info():
    s = _session.require()
    out({"path": _session.path, **spec_mod.summary(s)})


@project.command("set")
@click.option("--title")
@click.option("--version", "ver")
@click.option("--description")
@click.option("--server", "servers", multiple=True, help="Replace servers (repeatable)")
@handle
def project_set(title, ver, description, servers):
    def apply(s):
        info = s.setdefault("info", {})
        if title:
            info["title"] = title
        if ver:
            info["version"] = ver
        if description is not None:
            info["description"] = description
        if servers:
            s["servers"] = [{"url": u} for u in servers]
    mutate("project set", apply)
    out(spec_mod.summary(_session.spec), "Updated project")


# ── endpoint ─────────────────────────────────────────────────────────
@cli.group("endpoint")
def endpoint_group():
    """List and edit API endpoints."""


@endpoint_group.command("list")
@click.option("--tag")
@click.option("-q", "--query", help="Substring match on path/summary/operationId")
@handle
def endpoint_list(tag, query):
    out(endpoints.list_endpoints(_session.require(), tag, query))


@endpoint_group.command("show")
@click.argument("method")
@click.argument("path")
@handle
def endpoint_show(method, path):
    click.echo(json.dumps(endpoints.get(_session.require(), method, path), indent=2))


@endpoint_group.command("add")
@click.argument("method")
@click.argument("path")
@click.option("-s", "--summary", default="")
@click.option("-d", "--description", default="")
@click.option("-t", "--tag", "tags", multiple=True)
@click.option("--operation-id", default="")
@click.option("-P", "--param", "params", multiple=True,
              help="name:in[:type][:required][:key=value]")
@click.option("-b", "--body", "body_schema", help="Body schema: Name, $Name or array<$Name>")
@click.option("-r", "--response", "responses", multiple=True, help="code:description[:Schema]")
@click.option("--force", is_flag=True)
@handle
def endpoint_add(method, path, summary, description, tags, operation_id, params,
                 body_schema, responses, force):
    mutate(f"add {method.upper()} {path}", lambda s: endpoints.add(
        s, method, path, summary, description, tags, operation_id, params,
        body_schema, responses, force))
    out({"method": method.upper(), "path": path}, f"Added {method.upper()} {path}")


@endpoint_group.command("update")
@click.argument("method")
@click.argument("path")
@click.option("-s", "--summary")
@click.option("-d", "--description")
@click.option("-t", "--tag", "tags", multiple=True, help="Replaces tags")
@click.option("--operation-id")
@click.option("--deprecated/--no-deprecated", default=None)
@handle
def endpoint_update(method, path, summary, description, tags, operation_id, deprecated):
    mutate(f"update {method.upper()} {path}", lambda s: endpoints.update(
        s, method, path, summary, description, list(tags) if tags else None,
        operation_id, deprecated))
    out({"method": method.upper(), "path": path}, f"Updated {method.upper()} {path}")


@endpoint_group.command("remove")
@click.argument("method")
@click.argument("path")
@handle
def endpoint_remove(method, path):
    mutate(f"remove {method.upper()} {path}", lambda s: endpoints.remove(s, method, path))
    out({"removed": f"{method.upper()} {path}"}, f"Removed {method.upper()} {path}")


@endpoint_group.command("rename-path")
@click.argument("old")
@click.argument("new")
@handle
def endpoint_rename(old, new):
    mutate(f"rename {old}", lambda s: endpoints.rename_path(s, old, new))
    out({"from": old, "to": new}, f"Renamed {old} -> {new}")


@endpoint_group.command("set-param")
@click.argument("method")
@click.argument("path")
@click.option("-P", "--param", "params", multiple=True, required=True,
              help="name:in[:type][:required][:key=value]; replaces same name+in")
@handle
def endpoint_set_param(method, path, params):
    def apply(s):
        return [endpoints.set_param(s, method, path, p) for p in params]
    done = mutate(f"set params on {method.upper()} {path}", apply)
    out(done if _json else {p["name"]: p["in"] for p in done},
        f"Set {len(done)} param(s) on {method.upper()} {path}")


@endpoint_group.command("remove-param")
@click.argument("method")
@click.argument("path")
@click.argument("name")
@click.option("--in", "loc", type=click.Choice(["path", "query", "header", "cookie"]))
@handle
def endpoint_remove_param(method, path, name, loc):
    mutate(f"remove param {name}", lambda s: endpoints.remove_param(s, method, path, name, loc))
    out({"removed": name}, f"Removed param {name} from {method.upper()} {path}")


@endpoint_group.command("set-body")
@click.argument("method")
@click.argument("path")
@click.argument("schema")
@click.option("--content-type", default="application/json", show_default=True)
@click.option("--optional", is_flag=True, help="Body not required")
@handle
def endpoint_set_body(method, path, schema, content_type, optional):
    body = mutate(f"set body on {method.upper()} {path}", lambda s: endpoints.set_body(
        s, method, path, schema, content_type, not optional))
    out(body if _json else {"content-type": content_type, "required": not optional},
        f"Set body on {method.upper()} {path}")


@endpoint_group.command("remove-body")
@click.argument("method")
@click.argument("path")
@handle
def endpoint_remove_body(method, path):
    mutate(f"remove body on {method.upper()} {path}",
           lambda s: endpoints.remove_body(s, method, path))
    out({"removed": "requestBody"}, f"Removed body from {method.upper()} {path}")


@endpoint_group.command("set-response")
@click.argument("method")
@click.argument("path")
@click.argument("response")
@click.option("--content-type", default="application/json", show_default=True)
@handle
def endpoint_set_response(method, path, response, content_type):
    """RESPONSE is code:description[:Schema]; replaces the same status code."""
    code, resp = mutate(f"set response on {method.upper()} {path}",
                        lambda s: endpoints.set_response(s, method, path, response, content_type))
    out({"code": code, **resp} if _json else {"code": code, "description": resp["description"]},
        f"Set response {code} on {method.upper()} {path}")


@endpoint_group.command("remove-response")
@click.argument("method")
@click.argument("path")
@click.argument("code")
@handle
def endpoint_remove_response(method, path, code):
    mutate(f"remove response {code}", lambda s: endpoints.remove_response(s, method, path, code))
    out({"removed": code}, f"Removed response {code} from {method.upper()} {path}")


# ── schema ───────────────────────────────────────────────────────────
@cli.group("schema")
def schema_group():
    """Manage reusable data models (components.schemas)."""


@schema_group.command("list")
@handle
def schema_list():
    out(schemas.list_schemas(_session.require()))


@schema_group.command("show")
@click.argument("name")
@click.option("--sample", is_flag=True, help="Print generated sample data instead")
@handle
def schema_show(name, sample):
    s = _session.require()
    sch = schemas.get(s, name)
    click.echo(json.dumps(mock.sample_from_schema(s, sch) if sample else sch, indent=2))


@schema_group.command("add")
@click.argument("name")
@click.option("-f", "--field", "fields", multiple=True,
              help="name:type[:required][:nullable][:key=value] (type: string, $Other, array<T>...)")
@click.option("--json-def", help="Full schema as JSON string")
@click.option("-d", "--description", default="")
@click.option("--force", is_flag=True)
@handle
def schema_add(name, fields, json_def, description, force):
    if not fields and not json_def:
        raise ApidogError("Give at least one --field or --json-def")
    mutate(f"add schema {name}", lambda s: schemas.add(s, name, fields, json_def, description, force))
    out({"schema": name}, f"Added schema {name}")


@schema_group.command("remove")
@click.argument("name")
@click.option("--force", is_flag=True)
@handle
def schema_remove(name, force):
    mutate(f"remove schema {name}", lambda s: schemas.remove(s, name, force))
    out({"removed": name}, f"Removed schema {name}")


# ── validate / import / export ───────────────────────────────────────
@cli.command("validate")
@handle
def validate_cmd():
    """Check the spec: required fields, path params, $refs, duplicate operationIds."""
    result = run_validate(_session.require())
    if _json:
        click.echo(json.dumps(result, indent=2))
    else:
        for e in result["errors"]:
            click.echo(f"ERROR   {e}")
        for w in result["warnings"]:
            click.echo(f"warning {w}")
        click.echo("Valid" if result["valid"] else f"Invalid: {len(result['errors'])} error(s)")
    if not result["valid"] and not _repl:
        sys.exit(2)


@cli.command("import-postman")
@click.argument("collection", type=click.Path(exists=True))
@click.option("-o", "--output", type=click.Path(), help="Defaults to the -p file")
@click.option("--force", is_flag=True)
@handle
def import_postman_cmd(collection, output, force):
    """Convert a Postman v2.x collection into an OpenAPI project."""
    output = output or _session.missing or _session.path
    if not output:
        raise ApidogError("Give -o FILE (or -p FILE before the subcommand)")
    if os.path.exists(output) and not force:
        raise ApidogError(f"{output} exists (use --force to overwrite)")
    with open(collection, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except ValueError as e:
            raise ApidogError(f"Invalid JSON: {e}")
    _session.create(convert.import_postman(data), output)
    out({"path": _session.path, **spec_mod.summary(_session.spec)}, f"Imported -> {_session.path}")


@cli.group("export")
def export_group():
    """Export to OpenAPI (json/yaml), Postman, Markdown, curl."""


def _emit(text: str, output):
    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(text)
        out({"output": os.path.abspath(output), "bytes": len(text.encode())}, f"Wrote {output}")
    else:
        click.echo(text)


@export_group.command("openapi")
@click.option("-o", "--output", type=click.Path())
@click.option("--format", "fmt", type=click.Choice(["json", "yaml"]), default="json")
@handle
def export_openapi(output, fmt):
    _emit(spec_mod.dumps(_session.require(), fmt == "yaml"), output)


@export_group.command("postman")
@click.option("-o", "--output", type=click.Path())
@click.option("--base-url")
@handle
def export_postman(output, base_url):
    _emit(json.dumps(convert.to_postman(_session.require(), base_url), indent=2), output)


@export_group.command("markdown")
@click.option("-o", "--output", type=click.Path())
@handle
def export_markdown(output):
    _emit(convert.to_markdown(_session.require()), output)


@export_group.command("curl")
@click.option("--base-url")
@handle
def export_curl(base_url):
    rows = convert.to_curl(_session.require(), base_url)
    if _json:
        click.echo(json.dumps(rows, indent=2))
    else:
        for r in rows:
            click.echo(r["command"])


# ── mock ─────────────────────────────────────────────────────────────
@cli.group("mock")
def mock_group():
    """Local mock responses generated from the spec."""


@mock_group.command("request")
@click.argument("method")
@click.argument("path")
@click.option("--status", help="Pick a specific response code")
@handle
def mock_request(method, path, status):
    """Compute the mock response without starting a server."""
    r = mock.respond(_session.require(), method, path, status)
    click.echo(json.dumps(r, indent=2))


@mock_group.command("serve")
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=4010, type=int)
@handle
def mock_serve(host, port):
    """Serve mock responses on localhost (Ctrl+C to stop). X-Mock-Status header picks a code."""
    server = mock.make_server(_session.require(), host, port)
    click.echo(f"Mock server on http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ── session ──────────────────────────────────────────────────────────
@cli.group("session")
def session_group():
    """Undo/redo and history (REPL sessions)."""


@session_group.command("undo")
@handle
def session_undo():
    what = _session.undo()
    out({"undone": what}, f"Undid: {what}")


@session_group.command("redo")
@handle
def session_redo():
    _session.redo()
    out({"ok": True}, "Redone")


@session_group.command("history")
def session_history():
    out(list(_session.history))


# ── repl ─────────────────────────────────────────────────────────────
@cli.command("repl")
def repl():
    """Interactive session (default when no subcommand is given)."""
    global _repl
    from cli_anything.apidog.utils.repl_skin import ReplSkin
    _repl = True
    skin = ReplSkin("apidog", version="1.0.0")
    skin.print_banner()
    pt = skin.create_prompt_session()
    while True:
        try:
            name = os.path.basename(_session.path) if _session.path else ""
            line = skin.get_input(pt, project_name=name, modified=False).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        if line in ("exit", "quit", "q"):
            break
        if line == "help":
            click.echo(cli.get_help(click.Context(cli)))
            continue
        try:
            cli.main(args=shlex.split(line), prog_name="apidog", standalone_mode=False)
        except click.ClickException as e:
            e.show()
        except SystemExit:
            pass
        except Exception as e:
            skin.error(str(e))
    skin.print_goodbye()


def main():
    cli()


if __name__ == "__main__":
    main()
