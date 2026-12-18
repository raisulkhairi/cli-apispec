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

from cli_anything.apidog.core import (convert, endpoints, envs, http, mock, schemas,
                                       security, spec as spec_mod, testing)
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


@endpoint_group.command("set-security")
@click.argument("method")
@click.argument("path")
@click.option("-S", "--scheme", "items", multiple=True,
              help="Scheme name; repeat for alternatives, 'a+b' needs both, 'oauth:read|write' scopes")
@click.option("--none", "none", is_flag=True, help="Public endpoint (overrides global security)")
@click.option("--inherit", is_flag=True, help="Drop the override; use global security")
@handle
def endpoint_set_security(method, path, items, none, inherit):
    sec = mutate(f"set security on {method.upper()} {path}",
                 lambda s: security.set_endpoint_security(s, method, path, items, none, inherit))
    out({"security": sec}, f"Security on {method.upper()} {path}: "
        + ("inherits global" if sec is None else "public" if sec == [] else json.dumps(sec)))


@endpoint_group.command("add-example")
@click.argument("method")
@click.argument("path")
@click.argument("name")
@click.option("--value", required=True, help="JSON, or @file.json")
@click.option("--code", help="Response code (default: first 2xx)")
@click.option("--request", is_flag=True, help="Example for the request body instead")
@click.option("--summary", default="")
@click.option("--content-type", default="application/json", show_default=True)
@click.option("--force", is_flag=True)
@handle
def endpoint_add_example(method, path, name, value, code, request, summary, content_type, force):
    """Named example (e.g. 'empty', 'sold-out'). The mock serves it with
    --example NAME or the X-Mock-Example header."""
    val = security.parse_value(value)
    mutate(f"add example {name}", lambda s: security.add_example(
        s, method, path, name, val, code, request, summary, content_type, force))
    out({"example": name}, f"Added example {name} to {method.upper()} {path}")


@endpoint_group.command("remove-example")
@click.argument("method")
@click.argument("path")
@click.argument("name")
@click.option("--code")
@click.option("--request", is_flag=True)
@click.option("--content-type", default="application/json", show_default=True)
@handle
def endpoint_remove_example(method, path, name, code, request, content_type):
    mutate(f"remove example {name}", lambda s: security.remove_example(
        s, method, path, name, code, request, content_type))
    out({"removed": name}, f"Removed example {name}")


# ── security ─────────────────────────────────────────────────────────
@cli.group("security")
def security_group():
    """Auth schemes (bearer, basic, apikey, oauth2, openid) and where they apply."""


@security_group.command("list")
@handle
def security_list():
    out(security.list_schemes(_session.require()))


@security_group.command("add")
@click.argument("name")
@click.option("--type", "kind", required=True, type=click.Choice(security.TYPES))
@click.option("--in", "location", default="header", help="apikey: header|query|cookie")
@click.option("--param-name", help="apikey: header/query/cookie name (default X-API-Key)")
@click.option("--bearer-format", help="bearer: e.g. JWT")
@click.option("--flow", default="authorizationCode",
              help="oauth2: authorizationCode|clientCredentials|password|implicit")
@click.option("--token-url")
@click.option("--auth-url")
@click.option("--scope", "scopes", multiple=True, help="oauth2: name=description")
@click.option("--openid-url")
@click.option("-d", "--description", default="")
@click.option("--global", "make_global", is_flag=True, help="Require it on every endpoint")
@click.option("--force", is_flag=True)
@handle
def security_add(name, kind, location, param_name, bearer_format, flow, token_url, auth_url,
                 scopes, openid_url, description, make_global, force):
    def apply(s):
        sch = security.add_scheme(s, name, kind, location, param_name, bearer_format, flow,
                                  token_url, auth_url, scopes, openid_url, description, force)
        if make_global:
            security.set_global_security(s, [name])
        return sch
    sch = mutate(f"security add {name}", apply)
    out({"name": name, **sch}, f"Added security scheme {name}" + (" (global)" if make_global else ""))


@security_group.command("remove")
@click.argument("name")
@click.option("--force", is_flag=True, help="Also remove it from endpoints using it")
@handle
def security_remove(name, force):
    mutate(f"security remove {name}", lambda s: security.remove_scheme(s, name, force))
    out({"removed": name}, f"Removed security scheme {name}")


@security_group.command("set-global")
@click.option("-S", "--scheme", "items", multiple=True,
              help="Scheme name; repeat for alternatives, 'a+b' needs both")
@click.option("--none", "none", is_flag=True, help="No global security")
@handle
def security_set_global(items, none):
    sec = mutate("security set-global", lambda s: security.set_global_security(s, items, none))
    out({"security": sec}, "Global security: " + (json.dumps(sec) if sec else "none"))


# ── tags ─────────────────────────────────────────────────────────────
@cli.group("tag")
def tag_group():
    """Endpoint groups: descriptions, rename, remove."""


@tag_group.command("list")
@handle
def tag_list():
    out(security.list_tags(_session.require()))


@tag_group.command("set")
@click.argument("name")
@click.option("-d", "--description")
@click.option("--docs-url", help="External documentation URL")
@handle
def tag_set(name, description, docs_url):
    tag = mutate(f"tag set {name}", lambda s: security.set_tag(s, name, description, docs_url))
    out(tag, f"Saved tag {name}")


@tag_group.command("rename")
@click.argument("old")
@click.argument("new")
@handle
def tag_rename(old, new):
    n = mutate(f"tag rename {old}", lambda s: security.rename_tag(s, old, new))
    out({"from": old, "to": new, "endpoints": n}, f"Renamed tag {old} -> {new} on {n} endpoint(s)")


@tag_group.command("remove")
@click.argument("name")
@click.option("--force", is_flag=True, help="Also remove it from endpoints")
@handle
def tag_remove(name, force):
    mutate(f"tag remove {name}", lambda s: security.remove_tag(s, name, force))
    out({"removed": name}, f"Removed tag {name}")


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
@click.option("--one-of", "one_of", multiple=True, help="Alternative schema (repeat): exactly one matches")
@click.option("--any-of", "any_of", multiple=True, help="Alternative schema (repeat): one or more match")
@click.option("--all-of", "all_of", multiple=True,
              help="Schema to extend (repeat); --field adds extra fields on top")
@click.option("--discriminator", help="Property telling --one-of/--any-of members apart")
@click.option("-d", "--description", default="")
@click.option("--force", is_flag=True)
@handle
def schema_add(name, fields, json_def, one_of, any_of, all_of, discriminator, description, force):
    if not (fields or json_def or one_of or any_of or all_of):
        raise ApidogError("Give at least one --field, --json-def, --one-of, --any-of or --all-of")
    mutate(f"add schema {name}", lambda s: schemas.add(
        s, name, fields, json_def, description, force, one_of, any_of, all_of, discriminator))
    out({"schema": name}, f"Added schema {name}")


@schema_group.command("set-field")
@click.argument("name")
@click.argument("fields", nargs=-1, required=True)
@handle
def schema_set_field(name, fields):
    """Add or replace FIELDS (name:type[:required][:key=value]) on schema NAME."""
    mutate(f"set fields on {name}", lambda s: [schemas.set_field(s, name, f) for f in fields])
    out({"schema": name, "fields": [f.split(":", 1)[0] for f in fields]},
        f"Set {len(fields)} field(s) on {name}")


@schema_group.command("remove-field")
@click.argument("name")
@click.argument("field")
@handle
def schema_remove_field(name, field):
    mutate(f"remove field {field}", lambda s: schemas.remove_field(s, name, field))
    out({"schema": name, "removed": field}, f"Removed {field} from {name}")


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


@cli.group("import")
def import_group():
    """Import cURL, HAR, OpenAPI 3 / Swagger 2 (file or URL), Postman.

    With -p pointing at an existing project, the import is MERGED into it (existing
    endpoints and schemas are kept unless --force). Otherwise a new project is created
    at -o, or at the -p file."""


def _import_into(source: dict, output, force):
    """Merge into the open project, or create a new file."""
    from cli_anything.apidog.core import importers
    if output is None and _session.spec is not None:
        report = mutate("import", lambda s: importers.merge(s, source, force))
        msg = (f"Merged into {_session.path}: {len(report['endpoints_added'])} endpoint(s) added, "
               f"{len(report['endpoints_skipped'])} skipped (exist; --force replaces)")
        out(report if _json else {"added": len(report["endpoints_added"]),
                                  "skipped": len(report["endpoints_skipped"]),
                                  "schemas": len(report["schemas_added"])}, msg)
        return
    target = output or _session.missing
    if not target:
        raise ApidogError("Give -o FILE (or -p FILE before the subcommand)")
    if os.path.exists(target) and not force:
        raise ApidogError(f"{target} exists (use --force to overwrite)")
    _session.create(source, target)
    out({"path": _session.path, **spec_mod.summary(_session.spec)}, f"Imported -> {_session.path}")


def _read_text(path):
    if not os.path.isfile(path):
        raise ApidogError(f"File not found: {path}")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


@import_group.command("curl")
@click.argument("command")
@click.option("-o", "--output", type=click.Path())
@click.option("--title", help="Title for a new project")
@click.option("--force", is_flag=True)
@handle
def import_curl_cmd(command, output, title, force):
    """COMMAND is a curl command line, or @file holding one or more curl commands.
    Numeric/UUID path segments become {params}; JSON bodies get an inferred schema;
    Authorization / X-API-Key headers become security schemes."""
    from cli_anything.apidog.core import importers
    text = _read_text(command[1:]) if command.startswith("@") else command
    spec = importers.import_curl(importers.split_curl_commands(text))
    if title:
        spec["info"]["title"] = title
    _import_into(spec, output, force)


@import_group.command("har")
@click.argument("har_file", type=click.Path())
@click.option("-o", "--output", type=click.Path())
@click.option("--host", help="Only requests to this host name")
@click.option("--all", "include_all", is_flag=True, help="Keep non-JSON requests too")
@click.option("--title", help="Title for a new project")
@click.option("--force", is_flag=True)
@handle
def import_har_cmd(har_file, output, host, include_all, title, force):
    """HAR_FILE from the browser DevTools (Network > Save all as HAR). Response bodies
    become examples and inferred schemas."""
    from cli_anything.apidog.core import importers
    data = importers.parse_document(_read_text(har_file), har_file)
    spec = importers.import_har(data, host, include_all)
    if title:
        spec["info"]["title"] = title
    _import_into(spec, output, force)


@import_group.command("openapi")
@click.argument("source")
@click.option("-o", "--output", type=click.Path())
@click.option("--force", is_flag=True)
@handle
def import_openapi_cmd(source, output, force):
    """SOURCE is a file or http(s) URL with OpenAPI 3.x or Swagger 2.0 (JSON/YAML);
    Swagger 2.0 is converted to OpenAPI 3.0."""
    from cli_anything.apidog.core import importers
    if source.startswith(("http://", "https://")):
        text = importers.fetch(source)
    else:
        text = _read_text(source)
    spec = importers.to_openapi3(importers.parse_document(text, source))
    _import_into(spec, output, force)


@import_group.command("postman")
@click.argument("collection", type=click.Path())
@click.option("-o", "--output", type=click.Path())
@click.option("--force", is_flag=True)
@handle
def import_postman_merge_cmd(collection, output, force):
    """Postman v2.x collection (same as import-postman, but merges into -p if it exists)."""
    from cli_anything.apidog.core import importers
    data = importers.parse_document(_read_text(collection), collection)
    _import_into(convert.import_postman(data), output, force)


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


@export_group.command("html")
@click.option("-o", "--output", type=click.Path(), help="Default: print to stdout")
@click.option("--ui", type=click.Choice(["scalar", "swagger", "redoc"]), default="scalar",
              show_default=True)
@handle
def export_html(output, ui):
    """Single-file interactive docs (loads the UI from a CDN; the spec is embedded)."""
    from cli_anything.apidog.core import docs
    _emit(docs.render_html(_session.require(), ui), output)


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
@click.option("--example", help="Pick a named example (see endpoint add-example)")
@click.option("--smart", is_flag=True, help="Realistic fake data instead of placeholders")
@click.option("--seed", type=int, help="Repeatable fake data")
@handle
def mock_request(method, path, status, example, smart, seed):
    """Compute the mock response without starting a server."""
    r = mock.respond(_session.require(), method, path, status, smart, seed, example)
    click.echo(json.dumps(r, indent=2, ensure_ascii=False))


@mock_group.command("serve")
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=4010, type=int)
@click.option("--smart", is_flag=True, help="Realistic fake data (names, emails, dates...)")
@click.option("--seed", type=int, help="Same fake data on every call")
@handle
def mock_serve(host, port, smart, seed):
    """Serve mock responses on localhost (Ctrl+C to stop). Headers: X-Mock-Status picks
    a code, X-Mock-Example a named example, X-Mock-Seed fixes the fake data."""
    server = mock.make_server(_session.require(), host, port, smart, seed)
    click.echo(f"Mock server on http://{host}:{port}{'  [smart]' if smart else ''}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ── environments ─────────────────────────────────────────────────────
@cli.group("env")
def env_group():
    """Environments (dev/staging/prod): base URL, variables, local secrets."""


@env_group.command("list")
@handle
def env_list():
    out(envs.list_envs(_session.require(), _session.path))


@env_group.command("add")
@click.argument("name")
@click.option("--base-url", help="e.g. https://staging.example.com/api")
@click.option("--var", "variables", multiple=True, help="key=value (stored in the spec)")
@click.option("--force", is_flag=True, help="Replace an existing environment")
@click.option("--update", is_flag=True, help="Merge into an existing environment")
@handle
def env_add(name, base_url, variables, force, update):
    env = mutate(f"env add {name}", lambda s: envs.add(s, name, base_url, variables, force, update))
    out({"name": name, **env}, f"Saved environment {name}")


@env_group.command("remove")
@click.argument("name")
@handle
def env_remove(name):
    mutate(f"env remove {name}", lambda s: envs.remove(s, name))
    out({"removed": name}, f"Removed environment {name}")


@env_group.command("use")
@click.argument("name")
@handle
def env_use(name):
    """Make NAME the default environment for request/test (stored in .apispec.local.json)."""
    envs.use(_session.require(), _session.path, name)
    out({"active": name}, f"Active environment: {name}")


@env_group.command("secret")
@click.argument("name")
@click.argument("pairs", nargs=-1, required=True)
@handle
def env_secret(name, pairs):
    """Store key=value secrets (tokens, passwords) for NAME outside the spec, in
    .apispec.local.json next to it. Keep that file out of git."""
    envs.get(_session.require(), name)
    keys = envs.set_secrets(_session.path, name, pairs)
    exposed = envs.git_exposed(_session.path)
    out({"env": name, "secrets": keys, "file": envs.local_path(_session.path),
         "git_ignored": not exposed},
        f"Stored secrets for {name} in {envs.local_path(_session.path)}")
    if exposed:
        click.echo(f"warning: {envs.LOCAL_FILE} is not git-ignored; add it to .gitignore "
                   "so secrets are not committed", err=True)


# ── request (real HTTP) ──────────────────────────────────────────────
def _pairs(items, sep="="):
    result = {}
    for it in items:
        k, found, v = it.partition(sep)
        if not found or not k.strip():
            raise ApidogError(f"Bad value '{it}', expected key{sep}value")
        result[k.strip()] = v.strip() if sep == ":" else v
    return result


@cli.group("request")
def request_group():
    """Send real HTTP requests to a running API and check them against the spec."""


@request_group.command("send")
@click.argument("method")
@click.argument("path")
@click.option("-e", "--env", help="Environment (default: the active one)")
@click.option("-P", "--path-param", "path_params", multiple=True, help="name=value for {name}")
@click.option("-Q", "--query", "query", multiple=True, help="name=value")
@click.option("-H", "--header", "headers", multiple=True, help="'Name: value'")
@click.option("-d", "--data", "data", help="JSON body, raw text, or @file.json")
@click.option("--form", "form", multiple=True, help="name=value (urlencoded form)")
@click.option("--var", "variables", multiple=True, help="key=value overrides for {{key}}")
@click.option("--base-url", help="Override the environment/server base URL")
@click.option("--no-auth", is_flag=True, help="Do not fill auth from securitySchemes")
@click.option("--timeout", default=30.0, type=float, show_default=True)
@click.option("--strict", is_flag=True, help="Exit 2 when the response breaks the spec")
@handle
def request_send(method, path, env, path_params, query, headers, data, form, variables,
                 base_url, no_auth, timeout, strict):
    """Call METHOD PATH on the real server. PATH may be a template (/pets/{id} with
    -P id=7) or concrete (/pets/7). Auth comes from the spec's security and the
    environment's variables (token, apiKey, username/password, or the scheme name)."""
    s = _session.require()
    from cli_anything.apidog.core.http import _parse_body
    r = http.send(s, _session.path, method, path, env=env, variables=_pairs(variables),
                  timeout=timeout, path_params=_pairs(path_params), query=_pairs(query),
                  headers=_pairs(headers, ":"), body=_parse_body(data), form=_pairs(form),
                  base_url=base_url, auth=not no_auth)
    if _json:
        click.echo(json.dumps(r, indent=2, default=str))
    else:
        click.echo(f"{r['request']['method']} {r['request']['url']}"
                   + (f"  [env: {r['request']['env']}]" if r["request"]["env"] else ""))
        click.echo(f"-> {r['status']}  {r['time_ms']} ms  {r['size']} bytes")
        body = r["body"]
        click.echo(json.dumps(body, indent=2, ensure_ascii=False)
                   if isinstance(body, (dict, list)) else (body or ""))
        c = r["check"]
        if not c["documented"]:
            click.echo("check: endpoint not in spec")
        elif not c["status_documented"]:
            click.echo(f"check: status {r['status']} is not documented")
        elif c["errors"]:
            click.echo("check: response does not match the spec:")
            for e in c["errors"]:
                click.echo(f"  - {e}")
        else:
            click.echo(f"check: OK (matches response {c['matched_code']})")
        for n in r["notes"]:
            click.echo(f"note: {n}")
    bad = r["check"]["documented"] and (r["check"]["errors"] or not r["check"]["status_documented"])
    if strict and bad and not _repl:
        sys.exit(2)


# ── test scenarios ───────────────────────────────────────────────────
@cli.group("test")
def test_group():
    """Run API test scenarios (YAML/JSON) against a real or mock server."""


@test_group.command("run")
@click.argument("files", nargs=-1, required=True, type=click.Path())
@click.option("-e", "--env", help="Environment (default: file's env, then the active one)")
@click.option("--var", "variables", multiple=True, help="key=value")
@click.option("--base-url", help="Override the base URL for every step")
@click.option("--timeout", default=30.0, type=float, show_default=True)
@click.option("--bail", is_flag=True, help="Stop a scenario at its first failing step")
@click.option("--junit", "junit_out", type=click.Path(), help="Write a JUnit XML report")
@handle
def test_run(files, env, variables, base_url, timeout, bail, junit_out):
    """Run scenario FILES in order. Exit 1 when any step fails (for CI)."""
    s = _session.require()
    reports = [testing.run(s, _session.path, testing.load(f), env, _pairs(variables),
                           base_url, timeout, bail) for f in files]
    if junit_out:
        with open(junit_out, "w", encoding="utf-8") as fh:
            fh.write(testing.junit(reports))
    ok = all(r["passed"] for r in reports)
    if _json:
        click.echo(json.dumps(reports if len(reports) > 1 else reports[0], indent=2, default=str))
    else:
        for rep in reports:
            click.echo(f"{rep['name']}" + (f"  [env: {rep['env']}]" if rep["env"] else ""))
            for st in rep["steps"]:
                if st.get("skipped"):
                    click.echo(f"  -    {st['name']} (skipped)")
                    continue
                mark = "PASS" if st["passed"] else "FAIL"
                click.echo(f"  {mark} {st['name']}  {st.get('status') or ''} "
                           f"{st.get('time_ms', '')} ms")
                for f in st["failures"]:
                    click.echo(f"       - {f}")
            click.echo(f"  {rep['ran'] - rep['failed']}/{rep['ran']} passed"
                       + (f" ({rep['total'] - rep['ran']} not run)" if rep["ran"] < rep["total"] else "")
                       + f" in {rep['time_ms']} ms")
        if junit_out:
            click.echo(f"JUnit report: {junit_out}")
    if not ok and not _repl:
        sys.exit(1)


@test_group.command("scaffold")
@click.option("-o", "--output", type=click.Path(), help="Write to FILE (.yaml or .json)")
@click.option("--force", is_flag=True)
@handle
def test_scaffold(output, force):
    """Generate a starter scenario: one step per endpoint with status + schema checks."""
    scenario = testing.scaffold(_session.require())
    if output and os.path.exists(output) and not force:
        raise ApidogError(f"{output} exists (use --force to overwrite)")
    if output and not output.lower().endswith(".json"):
        import yaml
        text = yaml.safe_dump(scenario, sort_keys=False, allow_unicode=True)
    else:
        text = json.dumps(scenario, indent=2) + "\n"
    _emit(text, output)


# ── docs server ──────────────────────────────────────────────────────
@cli.group("docs")
def docs_group():
    """Browsable docs in the browser, with a built-in mock for 'Try it'."""


@docs_group.command("serve")
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=8080, type=int)
@click.option("--ui", type=click.Choice(["scalar", "swagger", "redoc"]), default="scalar",
              show_default=True)
@click.option("--no-mock", is_flag=True, help="Do not serve the mock under /mock")
@click.option("--plain", is_flag=True, help="Mock with placeholder data instead of smart data")
@click.option("--open", "open_browser", is_flag=True, help="Open the browser")
@handle
def docs_serve(host, port, ui, no_mock, plain, open_browser):
    """Serve docs at http://HOST:PORT/ (spec at /openapi.json, mock at /mock/...).
    The page reloads the spec file on every visit, so edits show after a refresh."""
    from cli_anything.apidog.core import docs
    _session.require()
    path = _session.path
    server = docs.make_server(_session.spec, host, port, ui, not no_mock, not plain,
                              spec_loader=lambda: spec_mod.load(path))
    url = f"http://{host}:{port}/"
    click.echo(f"Docs on {url}" + ("" if no_mock else f"  (mock: {url}mock)") + "  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ── codegen ──────────────────────────────────────────────────────────
@cli.command("codegen")
@click.option("-g", "--generator", help="e.g. typescript-axios, python, go, spring (see --list)")
@click.option("-o", "--output", type=click.Path(), help="Output folder")
@click.option("--prop", "props", multiple=True, help="Generator option key=value (repeat)")
@click.option("--npx", "use_npx", is_flag=True, help="Run it through npx (needs Java)")
@click.option("--docker", "use_docker", is_flag=True, help="Run it through docker")
@click.option("--list", "list_gens", is_flag=True, help="Show common generators")
@click.option("--dry-run", is_flag=True, help="Print the command only")
@handle
def codegen_cmd(generator, output, props, use_npx, use_docker, list_gens, dry_run):
    """Generate a client SDK or server stub with OpenAPI Generator."""
    from cli_anything.apidog.core import codegen
    if list_gens:
        out([{"generator": k, "what": v} for k, v in codegen.COMMON.items()],
            "Common generators (full list: openapi-generator-cli list):")
        return
    if not generator or not output:
        raise ApidogError("Give -g GENERATOR and -o FOLDER (or --list)")
    r = codegen.generate(_session.require(), generator, output, props, use_npx, use_docker, dry_run)
    out({**r, "command": " ".join(r["command"])},
        "Would run:" if dry_run else f"Generated {generator} in {r.get('output')}")


# ── diff / breaking changes ──────────────────────────────────────────
@cli.command("diff")
@click.argument("base", required=False, type=click.Path())
@click.argument("new", required=False, type=click.Path())
@click.option("--git", "git_rev", help="Compare with the -p file at this git revision (main, HEAD~1, v1.0)")
@click.option("--breaking-only", is_flag=True)
@click.option("--format", "fmt", type=click.Choice(["text", "markdown"]), default="text")
@click.option("--fail-on-breaking", is_flag=True, help="Exit 3 when there are breaking changes")
@handle
def diff_cmd(base, new, git_rev, breaking_only, fmt, fail_on_breaking):
    """Changes from BASE to NEW (NEW defaults to the -p file), with breaking changes
    flagged. Use --git REV instead of BASE to compare with a committed version."""
    from cli_anything.apidog.core import diff as diff_mod
    if git_rev:
        if not _session.path:
            raise ApidogError("--git needs -p FILE")
        if new or base:
            raise ApidogError("Give either --git REV or BASE [NEW], not both")
        old_spec, new_spec = diff_mod.load_git(git_rev, _session.path), _session.require()
    else:
        if not base:
            raise ApidogError("Give BASE (and NEW, or -p FILE), or --git REV")
        old_spec = spec_mod.load(base)
        new_spec = spec_mod.load(new) if new else _session.require()
    result = diff_mod.diff(old_spec, new_spec)
    if breaking_only:
        result["changes"] = [c for c in result["changes"] if c["breaking"]]
    if _json:
        click.echo(json.dumps(result, indent=2, default=str))
    elif fmt == "markdown":
        click.echo(diff_mod.to_markdown(result))
    else:
        for c in result["changes"]:
            mark = "BREAKING" if c["breaking"] else c["kind"]
            click.echo(f"{mark:<9} {c['where']}: {c['message']}")
        click.echo(f"{result['breaking']} breaking, {result['total']} change(s) total")
    if fail_on_breaking and result["breaking"] and not _repl:
        sys.exit(3)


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
    skin = ReplSkin("apidog", version="1.3.0")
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
