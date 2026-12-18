---
name: cli-apispec
description: Design and edit APIs offline on local OpenAPI 3.x files (the format Apidog imports/exports) - endpoints, params, bodies, responses, schemas with constraints, validation, Postman import/export, Markdown/curl export, local mock responses. No network or Apidog account.
---

# cli-apispec

Local-only API design. The project is an OpenAPI file (.json/.yaml). Every mutating command autosaves.
Always add `--json` (before the subcommand) for machine-readable output.

## Install
`npx cli-apispec` installs the `cli-anything-apidog` editor, the `cli-apispec` browser (Python 3.10+, own venv, linked into ~/.local/bin) and this skill.
If the command is missing, run that, or `pip install -e` the repo.

## Commands
Select the file with `-p FILE` before the subcommand, e.g. `cli-anything-apidog --json -p api.json endpoint list`.
`project new` and `import-postman` take `-o FILE`, or create the `-p` file when `-o` is left out.

- `project new [-o FILE] --title T [--server URL]` | `project info` | `project set --title/--version/--server`
- `endpoint list [--tag T] [-q TEXT]` | `endpoint show METHOD PATH`
- `endpoint add METHOD PATH -s SUMMARY -t TAG -P PARAM -b BODY -r RESPONSE [--operation-id ID]`
- `endpoint update METHOD PATH [-s] [-d] [-t] [--operation-id] [--deprecated/--no-deprecated]`
- `endpoint set-param METHOD PATH -P PARAM...` (adds, or replaces same name+in) | `remove-param METHOD PATH NAME [--in query]`
- `endpoint set-body METHOD PATH BODY [--content-type multipart/form-data] [--optional]` | `remove-body METHOD PATH`
- `endpoint set-response METHOD PATH RESPONSE [--content-type CT]` (replaces same code) | `remove-response METHOD PATH CODE`
- `endpoint remove METHOD PATH` | `endpoint rename-path OLD NEW` (keeps `{params}` in sync)
- `schema list|show NAME [--sample]|add NAME -f FIELD... [--json-def JSON]|remove NAME [--force]`
- `validate` (exit 2 when invalid) | `import-postman FILE [-o OUT]`
- `export openapi [--format yaml]|postman|markdown|curl [-o FILE] [--base-url URL]`
- `mock request METHOD PATH [--status 404]` | `mock serve [--port 4010]` (header `X-Mock-Status` picks a code)
- `session undo|redo|history` (REPL only; one-shot commands are not undoable)

## Syntax
- TYPE: `string|integer|number|boolean|object`, `$Schema`, `array<TYPE>` (bare `array` = items of any type). Quote `<>` in the shell.
- FIELD: `name:TYPE[:required][:nullable][:key=value...]`
- PARAM: `name:in[:TYPE][:required][:key=value...]`, in = `path|query|header|cookie`, TYPE defaults to string (`name:in::required` also works). Path params are always required.
- Attributes: `format=email`, `enum=a|b|c`, `desc=Text`, `example=V`, `default=V`, `min=N`, `max=N`, `pattern=RE`.
  `min/max` mean minimum/maximum for numbers, minLength/maxLength for strings, minItems/maxItems for arrays; on arrays `format/enum/pattern` apply to the items. Values may contain `:`; `required`/`nullable` stay flags anywhere.
- BODY: schema name (`Pet`), `$Pet`, `array<$Pet>` or a plain type.
- RESPONSE: `code:description[:BODY]`; the description may contain `:`.

Example: `-f 'email:string:required:format=email' -f 'role:string:enum=admin|user:default=user' -P 'limit:query:integer:min=1:max=100:default=20'`

## Reading a project's API
`cli-apispec` (no args) is an interactive menu for humans; tell the user to run it to browse or create APIs.
For yourself use the non-interactive forms, run in the project root (finds openapi.yaml, swagger.json, docs/openapi.yaml, ...):
- `cli-apispec --list` -> `GET    - /products [200, 404]` plus `200 - description` per response
- `cli-apispec --detail METHOD PATH CODE` -> URL, params, headers (auth), body sample, response sample, curl
- add `-p FILE` to pick the spec

## Agent workflow
1. `project new` -> `schema add` models first -> `endpoint add` referencing them.
2. Change an endpoint with `set-param/set-body/set-response`; no need to remove and re-add.
3. Run `validate`; fix errors before exporting.
4. `mock request` to check response shapes without a server.

Notes: schema names referenced by endpoints cannot be removed without `--force`; failed commands leave the file untouched.
`import-postman` brings paths, path/query/header params, JSON/form bodies, saved example responses, auth (bearer/basic/apikey) and a `baseUrl` variable as the server.
