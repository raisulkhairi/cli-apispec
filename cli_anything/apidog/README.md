<p align="center">
  <img src="assets/banner.svg" alt="/cli-apispec" width="100%">
</p>

# cli-anything-apidog

CLI for designing, testing, mocking and documenting APIs the Apidog way, on local files.
The project file is a standard OpenAPI 3.x document (JSON or YAML), which is what
Apidog imports and exports. No Apidog account or desktop app needed; the network is
only used when you call a real server, fetch a spec URL or run codegen through npx/docker.

```bash
pip install -e .

# design
cli-anything-apidog project new -o api.json --title "Pet API" --server http://localhost:3000
cli-anything-apidog -p api.json schema add Pet -f id:integer:required -f name:string:required
cli-anything-apidog -p api.json endpoint add GET /pets/{id} -s "Get pet" -r 200:OK:Pet -r 404:Not\ found
cli-anything-apidog -p api.json security add bearerAuth --type bearer --global
cli-anything-apidog -p api.json validate

# debug and test a running server
cli-anything-apidog -p api.json env add dev --base-url http://localhost:3000
cli-anything-apidog -p api.json env secret dev token=eyJ...      # kept in .apispec.local.json
cli-anything-apidog -p api.json request send GET /pets/{id} -e dev -P id=7
cli-anything-apidog -p api.json test scaffold -o smoke.yaml
cli-anything-apidog -p api.json test run smoke.yaml -e dev --junit report.xml

# mock, docs, change control
cli-anything-apidog -p api.json mock serve --port 4010 --smart
cli-anything-apidog -p api.json docs serve --open                 # docs + mock at /mock
cli-anything-apidog -p api.json diff --git main --fail-on-breaking

# import, export, codegen
cli-anything-apidog -p api.json import curl 'curl https://api.example.com/v1/users/42'
cli-anything-apidog -p api.json import openapi https://example.com/swagger.json
cli-anything-apidog -p api.json export postman -o pets.postman.json
cli-anything-apidog -p api.json export html -o docs.html
cli-anything-apidog -p api.json codegen -g typescript-axios -o sdk  # needs OpenAPI Generator

cli-anything-apidog            # REPL with undo/redo
```

Add `--json` before the subcommand for machine-readable output.
Round trip with Apidog: export OpenAPI from Apidog, edit here, import the file back.
