<p align="center">
  <img src="cli_anything/apidog/assets/banner.svg" alt="/cli-apispec — design and edit APIs offline on local OpenAPI 3.x files" width="100%">
</p>

# cli-apispec

Offline CLI and Claude Code skill for designing APIs on local OpenAPI 3.x files
(JSON or YAML), the format Apidog imports and exports. No network, no Apidog account,
no desktop app.

## Install

```bash
git clone https://github.com/raisulkhairi/cli-apispec.git
pip install -e cli-apispec            # Python 3.10+, installs `cli-anything-apidog`
mkdir -p ~/.claude/skills/cli-apispec && cp cli-apispec/SKILL.md ~/.claude/skills/cli-apispec/
```

## Example

```bash
cli-anything-apidog -p api.json project new --title "Pet API" --server http://localhost:3000
cli-anything-apidog -p api.json schema add Pet \
  -f 'id:integer:required:min=1' -f 'name:string:required:max=50' -f 'kind:string:enum=cat|dog'
cli-anything-apidog -p api.json endpoint add GET '/pets/{id}' -s "Get pet" --operation-id getPet \
  -r 200:OK:Pet -r '404:Not found'
cli-anything-apidog -p api.json endpoint set-param GET '/pets/{id}' -P 'id:path:integer:desc=Pet id'
cli-anything-apidog -p api.json endpoint set-response GET '/pets/{id}' '200:OK:array<$Pet>'
cli-anything-apidog -p api.json validate
cli-anything-apidog -p api.json export postman -o pets.postman.json
cli-anything-apidog -p api.json mock serve --port 4010
cli-anything-apidog                     # REPL with undo/redo
```

Add `--json` before the subcommand for machine-readable output. The full command and
syntax reference is in [SKILL.md](SKILL.md).

Round trip with Apidog: export OpenAPI from Apidog, edit here, import the file back.

## Tests

```bash
pip install -e '.[dev]' && pytest -q
```
