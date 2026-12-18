# TEST PLAN: cli-anything-apidog

## Test Inventory
- `test_core.py`: 36 unit tests (spec, endpoints, schemas, validate, convert, mock)
- `test_cli.py`: 9 CliRunner tests (end-to-end through the real CLI)
- `test_browse.py`: 13 tests (spec discovery, list/detail, wizard helpers, TUI driven by piped keystrokes)

## Unit plan
- spec: new/save/load round trip (json + yaml), atomic save, undo/redo, bad file errors
- endpoints: add (auto path params, unknown schema), duplicate, remove cleans empty path, update, rename
- schemas: add from fields / JSON, $ref fields, remove blocked while referenced
- validate: undeclared path param, duplicate operationId, unresolved $ref, unused schema warning
- convert: postman export shape, postman import, curl, markdown
- mock: sample generation, recursion guard, templated path match, 404, status override

## Workflows
1. Design: new project -> schema -> endpoints -> validate -> export postman/markdown.
2. Round trip: export postman -> import-postman -> same operation count.
3. Mock: `mock request` returns schema-shaped body; live server answers over HTTP.
