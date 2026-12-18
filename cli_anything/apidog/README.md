<p align="center">
  <img src="assets/banner.svg" alt="/cli-apispec — design and edit APIs offline on local OpenAPI 3.x files" width="100%">
</p>

# cli-anything-apidog

Offline CLI for designing APIs the Apidog way, working only on local files.
The project file is a standard OpenAPI 3.x document (JSON or YAML), which is what
Apidog imports and exports. No network, no Apidog account, no desktop app needed.

```bash
pip install -e .
cli-anything-apidog project new -o api.json --title "Pet API" --server http://localhost:3000
cli-anything-apidog -p api.json schema add Pet -f id:integer:required -f name:string:required
cli-anything-apidog -p api.json endpoint add GET /pets/{id} -s "Get pet" -r 200:OK:Pet -r 404:Not\ found
cli-anything-apidog -p api.json validate
cli-anything-apidog -p api.json export postman -o pets.postman.json
cli-anything-apidog -p api.json mock serve --port 4010
cli-anything-apidog            # REPL with undo/redo
```

Add `--json` before the subcommand for machine-readable output.
Round trip with Apidog: export OpenAPI from Apidog, edit here, import the file back.
