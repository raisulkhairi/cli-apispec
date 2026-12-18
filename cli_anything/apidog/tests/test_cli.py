import json
import threading
import urllib.request
from click.testing import CliRunner
from cli_anything.apidog import apidog_cli as A
from cli_anything.apidog.core import mock as M, spec as S


def run(*args):
    A._session = S.Session()
    A._repl = False
    return CliRunner().invoke(A.cli, list(args), catch_exceptions=False)


def test_full_design_flow(tmp_path):
    f = str(tmp_path / "api.json")
    assert run("project", "new", "-o", f, "--title", "Pets").exit_code == 0
    assert run("-p", f, "schema", "add", "Pet", "-f", "id:integer:required").exit_code == 0
    assert run("-p", f, "endpoint", "add", "GET", "/pets/{id}", "-r", "200:OK:Pet").exit_code == 0
    r = run("--json", "-p", f, "endpoint", "list")
    assert json.loads(r.output)[0]["path"] == "/pets/{id}"
    assert run("-p", f, "validate").exit_code == 0
    out = tmp_path / "pm.json"
    assert run("-p", f, "export", "postman", "-o", str(out)).exit_code == 0
    back = str(tmp_path / "back.json")
    assert run("import-postman", str(out), "-o", back).exit_code == 0
    assert run("--json", "-p", back, "project", "info").exit_code == 0


def test_errors_exit_nonzero(tmp_path):
    f = str(tmp_path / "api.json")
    run("project", "new", "-o", f, "--title", "T")
    assert run("-p", f, "project", "new", "-o", f, "--title", "T").exit_code == 1
    assert run("-p", f, "endpoint", "remove", "GET", "/nope").exit_code == 1
    assert run("-p", f, "schema", "add", "X").exit_code == 1
    assert run("-p", str(tmp_path / "missing.json"), "validate").exit_code == 1


def test_failed_mutation_leaves_file_intact(tmp_path):
    f = str(tmp_path / "api.json")
    run("project", "new", "-o", f, "--title", "T")
    before = open(f).read()
    assert run("-p", f, "endpoint", "add", "POST", "/x", "-b", "Ghost").exit_code == 1
    assert open(f).read() == before


def test_validate_fails_exit_2(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text(json.dumps({"openapi": "3.0.0", "info": {"title": "x", "version": "1"},
                             "paths": {"/a/{id}": {"get": {"responses": {"200": {"description": "ok"}}}}}}))
    assert run("-p", str(f), "validate").exit_code == 2


def test_yaml_project(tmp_path):
    f = str(tmp_path / "api.yaml")
    assert run("project", "new", "-o", f, "--title", "Y").exit_code == 0
    assert "openapi:" in open(f).read()


def test_live_mock_server():
    s = S.new_spec("T")
    from cli_anything.apidog.core import endpoints as E, schemas as SC
    SC.add(s, "P", ["id:integer"])
    E.add(s, "get", "/p", responses=["200:OK:P"])
    srv = M.make_server(s, "127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        body = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/p"))
        assert body == {"id": 0}
    finally:
        srv.shutdown()
        srv.server_close()


def test_project_new_with_p_flag(tmp_path):
    f = str(tmp_path / "api.json")
    r = run("-p", f, "project", "new", "--title", "P")       # -o defaults to -p
    assert r.exit_code == 0 and json.load(open(f))["info"]["title"] == "P"
    r = run("-p", str(tmp_path / "nope.json"), "endpoint", "list")
    assert r.exit_code == 1 and "project new" in r.output
    assert run("project", "new", "--title", "X").exit_code == 1  # no -o, no -p


def test_endpoint_edit_commands(tmp_path):
    f = str(tmp_path / "api.json")
    run("-p", f, "project", "new", "--title", "E")
    run("-p", f, "schema", "add", "Pet", "-f", "id:integer:required:min=1",
        "-f", "kind:string:enum=cat|dog")
    run("-p", f, "endpoint", "add", "POST", "/pets", "--operation-id", "c", "-s", "C")
    assert run("-p", f, "endpoint", "set-param", "POST", "/pets",
               "-P", "dry:query:boolean", "-P", "x-id:header::required").exit_code == 0
    assert run("-p", f, "endpoint", "set-body", "POST", "/pets", "Pet").exit_code == 0
    assert run("-p", f, "endpoint", "set-response", "POST", "/pets",
               "201:Created:Pet").exit_code == 0
    assert run("-p", f, "endpoint", "remove-response", "POST", "/pets", "200").exit_code == 0
    assert run("-p", f, "endpoint", "remove-param", "POST", "/pets", "dry").exit_code == 0
    op = json.load(open(f))["paths"]["/pets"]["post"]
    assert [p["name"] for p in op["parameters"]] == ["x-id"]
    assert list(op["responses"]) == ["201"] and "requestBody" in op
    assert run("-p", f, "validate").exit_code == 0
    r = run("--json", "-p", f, "mock", "request", "POST", "/pets")
    assert json.loads(r.output)["status"] == 201
    assert run("-p", f, "endpoint", "remove-body", "POST", "/pets").exit_code == 0
    assert run("-p", f, "endpoint", "set-body", "POST", "/pets", "Ghost").exit_code == 1


def test_import_postman_rich(tmp_path):
    coll = {
        "info": {"name": "Shop"},
        "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "x"}]},
        "variable": [{"key": "baseUrl", "value": "https://api.shop.test"}],
        "item": [{"name": "Orders", "item": [
            {"name": "Get order", "request": {
                "method": "GET",
                "url": {"raw": "{{baseUrl}}/orders/:id", "path": ["orders", ":id"]},
                "header": [{"key": "X-Tenant", "value": "1"},
                           {"key": "Content-Type", "value": "application/json"}]},
             "response": [{"name": "ok", "code": 200, "status": "OK", "body": '{"id": 7}'},
                          {"name": "missing", "code": 404, "status": "Not Found", "body": ""}]},
            {"name": "Upload", "request": {
                "method": "POST", "auth": {"type": "noauth"},
                "url": {"path": ["orders", "upload"]},
                "body": {"mode": "formdata", "formdata": [
                    {"key": "file", "type": "file"}, {"key": "note", "type": "text"}]}}},
        ]}],
    }
    src = tmp_path / "c.json"
    src.write_text(json.dumps(coll))
    f = str(tmp_path / "api.json")
    assert run("-p", f, "import-postman", str(src)).exit_code == 0   # -o defaults to -p
    s = json.load(open(f))
    assert s["servers"] == [{"url": "https://api.shop.test"}]
    assert s["security"] == [{"bearerAuth": []}]
    get = s["paths"]["/orders/{id}"]["get"]
    assert [p["name"] for p in get["parameters"]] == ["id", "X-Tenant"]
    assert get["responses"]["200"]["content"]["application/json"]["example"] == {"id": 7}
    assert get["responses"]["404"] == {"description": "Not Found"}
    up = s["paths"]["/orders/upload"]["post"]
    assert up["security"] == []
    props = up["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"]
    assert props["file"] == {"type": "string", "format": "binary"}
    r = run("--json", "-p", f, "mock", "request", "GET", "/orders/9")
    assert json.loads(r.output)["body"] == {"id": 7}
