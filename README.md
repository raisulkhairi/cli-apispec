<p align="center">
  <img src="cli_anything/apidog/assets/banner.svg" alt="/cli-apispec — design and edit APIs offline on local OpenAPI 3.x files" width="100%">
</p>

<p align="center">
  <a href="https://www.npmjs.com/package/cli-apispec"><img src="https://img.shields.io/npm/v/cli-apispec" alt="npm version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
</p>

# cli-apispec

Design, browse and mock APIs from the terminal, on a plain OpenAPI 3.x file in your
repo (the same format Apidog imports and exports). No network, no account, no
desktop app.

- **Interactive browser**: list every endpoint and response, open a detail page with
  URL, params, headers, body samples and curl, or create a new endpoint with a wizard.
- **Scriptable editor**: add and change endpoints, schemas and responses from scripts
  or AI agents, with `--json` output.
- **Checks and output**: validation, Postman import/export, Markdown docs, curl
  snippets and a local mock server.
- **Claude Code skill**: Claude can read and edit your API spec with the same tools.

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
| Attributes | `format=` `enum=a\|b` `desc=` `example=` `default=` `min=` `max=` `pattern=` |

Add `--json` before the subcommand for machine-readable output. [SKILL.md](SKILL.md)
has the full command reference.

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
