<p align="center">
  <img src="cli_anything/apidog/assets/banner.svg" alt="/cli-apispec — design, test and document APIs on local OpenAPI 3.x files" width="100%">
</p>

<p align="center">
  <a href="https://www.npmjs.com/package/cli-apispec"><img src="https://img.shields.io/npm/v/cli-apispec" alt="npm version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
</p>

# cli-apispec

Design, test, mock and document APIs from the terminal, on a plain OpenAPI 3.x file
in your repo (the same format Apidog imports and exports). No account, no desktop app;
the network is only used when you call a real server.

- **Interactive browser**: list every endpoint and response, open a detail page with
  URL, params, headers, body samples and curl, or create a new endpoint with a wizard.
- **Scriptable editor**: add and change endpoints, schemas and responses from scripts
  or AI agents, with `--json` output.
- **Checks and output**: validation, Postman import/export, Markdown docs, curl
  snippets and a local mock server.
- **Debug and test**: environments with local secrets, real requests checked against
  the spec, YAML test scenarios with assertions and JUnit output for CI.
- **Smart mock and docs**: realistic fake data, named examples, and a local docs site
  (Scalar, Swagger UI or Redoc) whose "Try it" answers from the mock.
- **Change control**: breaking-change diff against a file or a git revision.
- **Import and codegen**: cURL, HAR, Swagger 2.0, OpenAPI URLs, Postman; client and
  server code through OpenAPI Generator.
- **Claude Code skill**: Claude can read and edit your API spec with the same tools.

## Compared with Apidog and Postman

Apidog and Postman are full API platforms. cli-apispec focuses on one job: keeping the
API spec in your repo and working on it quickly from the terminal.

| | cli-apispec | Apidog / Postman |
|---|---|---|
| Where the API lives | A plain OpenAPI file in your git repo | In the app's workspace, synced to their cloud |
| Account and network | Neither needed | Sign-in needed for sync and most features |
| Reviewing changes | Diffs and pull requests, next to the code | Mostly inside the app; git sync depends on the product and plan |
| Format | Standard OpenAPI 3.x, no lock-in | Extra data (tests, environments, scripts) in their own format |
| Automation and AI agents | Every action is a command, with `--json` output | Mostly GUI; CLIs need a workspace and token |
| CI | `validate`, `test run --junit` and `diff --fail-on-breaking` exit non-zero, no account | Test runs need a cloud project or API key |
| Debug and tests | `request send` and YAML scenarios, checked against the spec | GUI request builder, visual test scenarios |
| Footprint | Small Python CLI in the terminal | Desktop app (Electron) |
| Mock server | `mock serve --smart`, local and offline | Hosted or in-app mock |
| Docs | `docs serve` / `export html`, self-hosted | Hosted docs sites |
| Claude Code | Ships as a skill that works offline on the file | Through their MCP servers, which need an account and network |

Apidog or Postman is still the better tool when you need to:

- build requests and tests by clicking rather than writing commands or YAML
- collaborate in real time, with comments and per-user permissions
- publish hosted docs with custom domains, or run performance/load tests
- use GraphQL, gRPC, WebSocket or SOAP (cli-apispec is REST/OpenAPI only)

They also work together: export OpenAPI from Apidog or Postman, edit it here, and import
it back (see [Working with Apidog](#working-with-apidog)).

## Quick start

Needs Node 18+ and Python 3.10+.

```bash
npx cli-apispec        # install or update
cd my-project
cli-apispec            # browse or create APIs
```

## Browse and create: `cli-apispec`

Run it in a project folder. It finds the spec (`openapi.yaml`, `swagger.json`,
`api.json`, `docs/openapi.yaml`, ...) and skips `node_modules`, `dist` and similar
folders. When it finds several, it asks which one to use. When it finds none, it
offers to create one.

```
 cli-apispec · Shop · openapi.yaml
 ❯ Create API
   List API (3)
   Open docs in browser
   Quit
```

### List API

```
 ❯ GET    - /products [200, 404]          →   ❯ 200 - success get products   →   detail page
   POST   - /products [201, 400]                404 - products empty
```

The detail page shows the full URL, path and query params, request headers (auth
included), the request body sample, the response body sample and a ready-to-run curl.

### Create API

A step-by-step wizard:

1. Name, for example `Get products`
2. Method
3. Path, suggested from the name (`/products`, `/product/{id}`)
4. Tag
5. Path param types
6. Query params, headers and request body
7. Responses: status, description and body (add as many as you need)
8. Preview, then save

A body can use an existing schema, or a new one that you define field by field. It
can be a single object or a list.

### Open docs in browser

Starts a local docs site (Scalar) for the spec and opens it. "Try it" answers from a
built-in mock with realistic data, so no backend is needed. The page re-reads the spec
on every refresh, and the server stops when you quit the menu.

![Docs site generated from the spec](docs/screenshots/docs-overview.png)

### Keys

| Key | Action |
|---|---|
| `↑` `↓` | Move |
| `Enter` | Select |
| `Esc` `←` | Back one step (your answers are kept) |
| `/` | Search the list |
| `q` | Quit |

In text prompts the dim value is a suggestion: `Enter` keeps it, typing replaces it.

### Without a terminal

For pipes, CI and agents:

```bash
cli-apispec --list                      # endpoints and their responses
cli-apispec --detail GET /products 200  # one detail page
cli-apispec -p api/spec.yaml --list     # pick the spec file
```

## Edit from scripts: `cli-anything-apidog`

```bash
cli-anything-apidog -p api.json project new --title "Pet API" --server http://localhost:3000
cli-anything-apidog -p api.json schema add Pet \
  -f 'id:integer:required:min=1' -f 'name:string:required:max=50' -f 'kind:string:enum=cat|dog'
cli-anything-apidog -p api.json endpoint add GET '/pets/{id}' -s "Get pet" \
  -r 200:OK:Pet -r '404:Not found'
cli-anything-apidog -p api.json endpoint set-param GET '/pets/{id}' -P 'id:path:integer:desc=Pet id'
cli-anything-apidog -p api.json endpoint set-response GET '/pets/{id}' '200:OK:array<$Pet>'
cli-anything-apidog -p api.json validate
cli-anything-apidog -p api.json export postman -o pets.postman.json
cli-anything-apidog -p api.json mock serve --port 4010
cli-anything-apidog                     # REPL with undo/redo
```

| Part | Syntax |
|---|---|
| Type | `string` `integer` `number` `boolean` `object`, `$Schema`, `array<Type>` |
| Field | `name:type[:required][:nullable][:key=value...]` |
| Param | `name:in[:type][:required][:key=value...]`, where `in` is `path`, `query`, `header` or `cookie` |
| Response | `code:description[:Schema]` |
| Security | `-S name` (repeat = alternatives), `-S a+b` (both), `-S oauth:read\|write` (scopes) |
| Attributes | `format=` `enum=a\|b` `desc=` `example=` `default=` `min=` `max=` `pattern=` |

Add `--json` before the subcommand for machine-readable output. [SKILL.md](SKILL.md)
has the full command reference.

## Debug and test a running API

```bash
cli-anything-apidog -p api.json env add dev --base-url http://localhost:3000
cli-anything-apidog -p api.json env secret dev token=eyJ...   # stored in .apispec.local.json
cli-anything-apidog -p api.json env use dev
cli-anything-apidog -p api.json request send GET '/pets/{id}' -P id=7   # checks the response against the spec
cli-anything-apidog -p api.json test scaffold -o tests/smoke.yaml     # one step per endpoint
cli-anything-apidog -p api.json test run tests/*.yaml --junit report.xml
```

![request send: real HTTP call checked against the spec](docs/screenshots/request-send.png)

![test run: scenario with assertions and JUnit report](docs/screenshots/test-run.png)

Keep `.apispec.local.json` out of git; `env secret` warns when it is not ignored.
Auth headers come from the spec's security schemes: variables `token` (bearer/oauth2),
`apiKey`, or `username` + `password`. Scenario syntax is in [SKILL.md](SKILL.md).

## Mock, docs, diff, import, codegen

```bash
cli-anything-apidog -p api.json mock serve --smart              # realistic fake data
cli-anything-apidog -p api.json docs serve --open               # docs + mock at /mock
cli-anything-apidog -p api.json export html -o docs/index.html  # one static page
cli-anything-apidog -p api.json diff --git main --fail-on-breaking
cli-anything-apidog -p api.json import curl 'curl https://api.example.com/v1/users/42'
cli-anything-apidog -p api.json import har capture.har --host api.example.com
cli-anything-apidog -p api.json import openapi https://example.com/swagger.json
cli-anything-apidog -p api.json codegen -g typescript-axios -o sdk   # needs OpenAPI Generator
```

Imports merge into the `-p` file when it exists and keep existing endpoints unless
`--force` is given.

`docs serve` lists the built-in mock as the first server, so "Try it" works without a
backend and returns realistic data:

![Try it answered by the smart mock](docs/screenshots/docs-try-it.png)

`diff` flags what would break existing clients; `--fail-on-breaking` stops CI:

![diff: breaking changes between two versions of the spec](docs/screenshots/diff.png)

## Claude Code skill

`npx cli-apispec` also installs the skill in `~/.claude/skills/cli-apispec`. Start a
new Claude Code session and ask, for example, "add a GET /orders endpoint to our API
spec" or "what does POST /products return?".

## Install options

```bash
npx cli-apispec [install|uninstall] [options]
```

| Option | Effect |
|---|---|
| `--project` | Put the skill in `./.claude/skills` for the current project only |
| `--skill-only` | Only install the skill |
| `--cli-only` | Only install the commands |
| `--python PATH` | Use a specific Python 3.10+ interpreter |
| `uninstall` | Remove the commands, their virtualenv and the skill |

The commands live in their own virtualenv (`~/.local/share/cli-apispec/venv`) and are
linked into `~/.local/bin`. If the npm registry is blocked, run
`npx github:raisulkhairi/cli-apispec` instead.

## Working with Apidog

Export your project from Apidog as OpenAPI, edit the file here, then import it back.
Keep the file in git so API changes go through pull requests together with the code.

## Development

```bash
git clone https://github.com/raisulkhairi/cli-apispec.git
cd cli-apispec
pip install -e '.[dev]'
pytest -q
```

## License

MIT, see [LICENSE](LICENSE).
