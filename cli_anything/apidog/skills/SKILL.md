---
name: cli-apispec
description: Design, test and document APIs on local OpenAPI 3.x files (the format Apidog imports/exports) - endpoints, params, bodies, responses, schemas (oneOf/allOf), security schemes, tags, examples, validation; environments and real HTTP requests checked against the spec; YAML test scenarios with assertions and JUnit; smart mock data; breaking-change diff; import from cURL/HAR/Swagger 2/Postman/URL; HTML docs server; codegen. No Apidog account.
---

# cli-apispec

API design on a local OpenAPI file (.json/.yaml); every mutating command autosaves. Only `request`, `test run`, `import openapi URL` and `codegen --npx/--docker` touch the network.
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
- `schema add NAME --one-of A --one-of B [--discriminator prop]` | `--any-of ...` | `--all-of Base -f extra:string`
- `schema set-field NAME FIELD...` (adds or replaces) | `schema remove-field NAME FIELD`
- `endpoint add-example METHOD PATH NAME --value JSON|@file [--code 404] [--request] [--summary S]` | `remove-example`
- `security add NAME --type bearer|basic|apikey|oauth2|openid [--in query --param-name key] [--bearer-format JWT] [--flow clientCredentials --token-url U --scope read=Read] [--global]`
- `security list|remove NAME [--force]|set-global -S NAME... [--none]`
- `endpoint set-security METHOD PATH -S NAME... | --none (public) | --inherit` (`-S a+b` = both, `-S oauth:read|write` = scopes)
- `tag list|set NAME -d DESC|rename OLD NEW|remove NAME [--force]`
- `validate` (exit 2 when invalid) | `import-postman FILE [-o OUT]`
- `import curl 'curl ...'|@file` | `import har FILE [--host H]` | `import openapi FILE|URL` (Swagger 2 converted) | `import postman FILE`.
  With an existing `-p` file they MERGE into it (existing endpoints kept unless `--force`); else they create `-o`/`-p`.
- `export openapi [--format yaml]|postman|markdown|curl|html [--ui scalar|swagger|redoc] [-o FILE] [--base-url URL]`
- `mock request METHOD PATH [--status 404] [--example NAME] [--smart] [--seed N]` | `mock serve [--port 4010] [--smart] [--seed N]`
  (headers `X-Mock-Status`, `X-Mock-Example`, `X-Mock-Seed`; `--smart` = realistic names/emails/dates honoring enum/min/max/pattern)
- `env add NAME --base-url URL [--var k=v] [--update]` | `env list|use NAME|remove NAME` | `env secret NAME k=v...` (secrets go to `.apispec.local.json`, never the spec)
- `request send METHOD PATH [-e ENV] [-P id=7] [-Q k=v] [-H 'K: V'] [-d JSON|@file] [--form k=v] [--var k=v] [--strict]`
  Real HTTP; PATH may be `/pets/{id}` or `/pets/7`; `{{var}}` in any value; auth filled from the spec's security using variables `token` / `apiKey` / `username`+`password` (or the scheme name). Output includes `check` (status documented, schema errors); `--strict` exits 2 on mismatch.
- `test scaffold [-o tests.yaml]` | `test run FILE... [-e ENV] [--var k=v] [--base-url URL] [--bail] [--junit out.xml]` (exit 1 on failure)
- `diff BASE [NEW]` or `diff --git main` (NEW = `-p` file) `[--breaking-only] [--format markdown] [--fail-on-breaking]` (exit 3)
- `docs serve [--port 8080] [--ui scalar] [--no-mock] [--open]` -> docs at `/`, spec at `/openapi.json`, smart mock at `/mock/...` ("Try it" works), reloads the file on refresh
- `codegen -g typescript-axios|python|go|spring|... -o DIR [--prop k=v] [--npx|--docker] [--dry-run]` | `codegen --list` (needs OpenAPI Generator + Java)
- `session undo|redo|history` (REPL only; one-shot commands are not undoable)

## Syntax
- TYPE: `string|integer|number|boolean|object`, `$Schema`, `array<TYPE>` (bare `array` = items of any type). Quote `<>` in the shell.
- FIELD: `name:TYPE[:required][:nullable][:key=value...]`
- PARAM: `name:in[:TYPE][:required][:key=value...]`, in = `path|query|header|cookie`, TYPE defaults to string (`name:in::required` also works). Path params are always required.
- Attributes: `format=email`, `enum=a|b|c`, `desc=Text`, `example=V`, `default=V`, `min=N`, `max=N`, `pattern=RE`.
  `min/max` mean minimum/maximum for numbers, minLength/maxLength for strings, minItems/maxItems for arrays; on arrays `format/enum/pattern` apply to the items. Values may contain `:`; `required`/`nullable` stay flags anywhere.
- BODY: schema name (`Pet`), `$Pet`, `array<$Pet>` or a plain type.
- RESPONSE: `code:description[:BODY]`; the description may contain `:`.

Test scenario (YAML):
```yaml
name: Pet flow
variables: {petName: Rex}
steps:
  - name: create
    request: POST /pets
    body: {name: "{{petName}}"}
    expect: {status: 201, schema: true, time_ms: {lt: 2000}, body: {$.name: "{{petName}}", $.id: {type: integer}}}
    extract: {petId: $.id}          # also 'header:Location', 'status'
  - request: GET /pets/{{petId}}
    expect: {status: 200, headers: {Content-Type: {contains: json}}}
```
Assertion ops: `eq ne exists gt gte lt lte contains in matches type len empty`; a bare value means `eq`.
JSONPath: `$.a.b[0]`, `$.items[*].id`, `$.items.length`, `$['x-y']`. Dynamic vars: `{{$uuid}} {{$timestamp}} {{$randomInt}} {{$randomEmail}}`.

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
4. `mock request [--smart]` to check response shapes without a server.
5. Against a running server: `env add dev --base-url ...` + `env secret dev token=...` + `env use dev`, then `request send` or `test scaffold` -> edit -> `test run`.
6. Before merging spec changes: `diff --git main --fail-on-breaking`.

Notes: schema names referenced by endpoints cannot be removed without `--force`; failed commands leave the file untouched.
`import-postman` brings paths, path/query/header params, JSON/form bodies, saved example responses, auth (bearer/basic/apikey) and a `baseUrl` variable as the server.
