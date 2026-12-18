"""Tests for request/env, test runner, smart mock, diff, security/tags/examples,
importers, docs server and codegen."""

import json
import re
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from click.testing import CliRunner

from cli_anything.apidog import apidog_cli as A
from cli_anything.apidog.core import (codegen, diff as D, docs, endpoints as E, envs, fake,
                                      http, importers as I, mock as M, schemas as SC,
                                      security as SEC, spec as S, testing as T)
from cli_anything.apidog.core.check import check
from cli_anything.apidog.core.spec import ApidogError
from cli_anything.apidog.core.validate import validate


def run(*args):
    A._session = S.Session()
    A._repl = False
    return CliRunner().invoke(A.cli, list(args), catch_exceptions=False)


# ── a small stateful API to test against ────────────────────────────
class _Api(BaseHTTPRequestHandler):
    pets = {}

    def _reply(self, code, body=None, headers=()):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Auth-Seen", self.headers.get("Authorization", ""))
        self.send_header("X-Key-Seen", self.headers.get("X-API-Key", ""))
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        pid = len(self.pets) + 1
        self.pets[pid] = {"id": pid, "name": body.get("name")}
        self._reply(201, self.pets[pid])

    def do_GET(self):
        m = re.fullmatch(r"/pets/(\d+)", self.path.split("?")[0])
        if self.path.startswith("/bad"):
            return self._reply(200, {"id": "not-a-number"})
        if m and int(m.group(1)) in self.pets:
            return self._reply(200, self.pets[int(m.group(1))])
        self._reply(404, {"error": "nf"})

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    _Api.pets = {}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def api():
    s = S.new_spec("Pets", server="http://unused.test")
    SC.add(s, "Pet", ["id:integer:required", "name:string:required"])
    SC.add(s, "NewPet", ["name:string:required"])
    E.add(s, "post", "/pets", body_schema="NewPet", responses=["201:Created:Pet"])
    E.add(s, "get", "/pets/{id}", responses=["200:OK:Pet", "404:Missing"])
    E.add(s, "get", "/bad", responses=["200:OK:Pet"])
    SEC.add_scheme(s, "bearerAuth", "bearer")
    SEC.set_global_security(s, ["bearerAuth"])
    return s


@pytest.fixture
def project(tmp_path, api, server):
    f = tmp_path / "api.json"
    envs.add(api, "dev", server, ["petName=Rex"])
    S.save(api, str(f))
    return str(f)


# ── 1. environments + request ───────────────────────────────────────
def test_interpolate_keeps_types_and_errors():
    ctx = {"id": 7, "name": "Rex"}
    assert envs.interpolate("{{id}}", ctx) == 7
    assert envs.interpolate("/pets/{{id}}?n={{name}}", ctx) == "/pets/7?n=Rex"
    assert envs.interpolate({"a": ["{{name}}"]}, ctx) == {"a": ["Rex"]}
    assert re.fullmatch(r"[0-9a-f-]{36}", envs.interpolate("{{$uuid}}", {}))
    with pytest.raises(ApidogError):
        envs.interpolate("{{missing}}", ctx)


def test_env_secrets_stay_out_of_spec(project):
    assert run("-p", project, "env", "secret", "dev", "token=s3cret-value").exit_code == 0
    assert "s3cret" not in open(project).read()
    assert run("-p", project, "env", "use", "dev").exit_code == 0
    rows = json.loads(run("--json", "-p", project, "env", "list").output)
    assert rows[0]["active"] and rows[0]["secrets"] == ["token"]


def test_request_send_fills_auth_and_checks_schema(project, api):
    run("-p", project, "env", "secret", "dev", "token=tok-123456789")
    r = http.send(S.load(project), project, "POST", "/pets", env="dev", body={"name": "Rex"})
    assert r["status"] == 201 and r["body"]["name"] == "Rex"
    assert r["headers"]["X-Auth-Seen"] == "Bearer tok-123456789"
    assert r["request"]["headers"]["Authorization"].endswith("6789")
    assert "tok-1" not in r["request"]["headers"]["Authorization"]  # masked in output
    assert r["check"] == {"documented": True, "status_documented": True,
                          "matched_code": "201", "errors": []}
    bad = http.send(S.load(project), project, "GET", "/bad", env="dev")
    assert any("expected integer" in e for e in bad["check"]["errors"])


def test_request_cli_template_path_and_strict(project):
    run("-p", project, "env", "use", "dev")
    run("-p", project, "env", "secret", "dev", "token=x")
    r = run("--json", "-p", project, "request", "send", "POST", "/pets", "-d", '{"name":"A"}')
    assert json.loads(r.output)["status"] == 201
    r = run("--json", "-p", project, "request", "send", "GET", "/pets/{id}", "-P", "id=1")
    assert json.loads(r.output)["body"]["name"] == "A"
    assert run("-p", project, "request", "send", "GET", "/bad", "--strict").exit_code == 2
    assert run("-p", project, "request", "send", "GET", "/pets/{id}").exit_code == 1


def test_apikey_query_and_basic_auth(api):
    SEC.add_scheme(api, "k", "apikey", location="query", param_name="key")
    E.update(api, "get", "/bad")
    api["paths"]["/bad"]["get"]["security"] = [{"k": []}]
    p = http.build(api, "GET", "/bad", {"baseUrl": "http://x", "apiKey": "abc"})
    assert p["url"] == "http://x/bad?key=abc"
    SEC.add_scheme(api, "b", "basic")
    api["paths"]["/bad"]["get"]["security"] = [{"b": []}]
    p = http.build(api, "GET", "/bad", {"baseUrl": "http://x", "username": "u", "password": "p"})
    assert p["headers"]["Authorization"] == "Basic dTpw"
    p = http.build(api, "GET", "/bad", {"baseUrl": "http://x"})
    assert p["notes"] and "username" in p["notes"][0]


# ── 2. test scenarios ───────────────────────────────────────────────
def test_jsonpath():
    data = {"a": {"b": [{"c": 1}, {"c": 2}]}, "x-y": 3}
    assert T.jsonpath(data, "$.a.b[1].c") == 2
    assert T.jsonpath(data, "$.a.b[-1].c") == 2
    assert T.jsonpath(data, "$.a.b[*].c") == [1, 2]
    assert T.jsonpath(data, "$.a.b.length") == 2
    assert T.jsonpath(data, "$['x-y']") == 3
    assert T.jsonpath(data, "$.nope") is T._MISSING
    with pytest.raises(ApidogError):
        T.jsonpath(data, "a.b")


def test_scenario_extract_and_failures(tmp_path, project):
    run("-p", project, "env", "secret", "dev", "token=x")
    scen = tmp_path / "flow.yaml"
    scen.write_text("""
name: flow
env: dev
steps:
  - name: create
    request: POST /pets
    body: {name: "{{petName}}"}
    expect:
      status: 201
      schema: true
      headers: {Content-Type: {contains: json}}
      body: {$.name: "{{petName}}", $.id: {type: integer, gte: 1}}
    extract: {petId: $.id}
  - name: read back
    request: GET /pets/{{petId}}
    expect: {status: 200, body: {$.id: "{{petId}}"}}
  - name: broken
    request: GET /bad
    expect: {schema: true, body: {$.missing: {exists: true}}}
""")
    junit = tmp_path / "r.xml"
    r = run("--json", "-p", project, "test", "run", str(scen), "--junit", str(junit))
    assert r.exit_code == 1
    rep = json.loads(r.output)
    assert [s["passed"] for s in rep["steps"]] == [True, True, False]
    fails = rep["steps"][2]["failures"]
    assert any(f.startswith("schema:") for f in fails) and any("$.missing" in f for f in fails)
    assert 'failures="1"' in junit.read_text()


def test_scaffold_runs_against_mock(tmp_path, api):
    scen = T.scaffold(api)
    assert [s["request"] for s in scen["steps"]][1] == "GET /pets/{{id}}"
    assert scen["variables"] == {"id": "CHANGE_ME"}
    srv = M.make_server(api, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        rep = T.run(api, None, scen, variables={"id": 1, "token": "t"}, base_url=base)
        assert rep["passed"], rep
    finally:
        srv.shutdown()
        srv.server_close()


# ── 3. smart mock ───────────────────────────────────────────────────
def test_fake_data_matches_schema_and_is_repeatable():
    s = S.new_spec("T")
    SC.add(s, "User", ["id:integer:required", "email:string:required", "fullName:string",
                       "createdAt:string:format=date-time", "role:string:enum=a|b",
                       "age:integer:min=20:max=25", "code:string:pattern=^[A-Z]{3}-\\d{4}$",
                       "nick:string:min=3:max=5", "tags:array<string>:min=2:max=2",
                       "score:number:min=1:max=2", "id2:string:format=uuid"])
    sch = {"$ref": "#/components/schemas/User"}
    for seed in range(20):
        value = fake.generate(s, sch, fake.Faker(seed))
        assert check(s, sch, value) == [], (seed, value)
    a = fake.generate(s, sch, fake.Faker(5))
    assert a == fake.generate(s, sch, fake.Faker(5))
    assert "@" in a["email"] and " " in a["fullName"]


def test_mock_smart_and_examples(api):
    plain = M.respond(api, "GET", "/pets/1")
    assert plain["body"] == {"id": 0, "name": "string"}
    smart = M.respond(api, "GET", "/pets/1", smart=True, seed=1)
    assert smart["body"]["name"] != "string"
    SEC.add_example(api, "get", "/pets/{id}", "rex", {"id": 9, "name": "Rex"})
    assert M.respond(api, "GET", "/pets/1")["body"]["name"] == "Rex"
    assert M.respond(api, "GET", "/pets/1", example="rex")["body"]["id"] == 9
    with pytest.raises(ApidogError):
        M.respond(api, "GET", "/pets/1", example="nope")


# ── 4. diff ─────────────────────────────────────────────────────────
def test_diff_flags_breaking_changes(api):
    import copy
    new = copy.deepcopy(api)
    SC.set_field(new, "Pet", "name:string")                 # response field no longer required
    SC.set_field(new, "NewPet", "age:integer:required")     # new required request field
    E.set_param(new, "get", "/pets/{id}", "v:query::required")
    E.remove(new, "get", "/bad")
    E.add(new, "get", "/cats", responses=["200:OK"])
    r = D.diff(api, new)
    msgs = {(c["where"], c["message"]): c["breaking"] for c in r["changes"]}
    assert msgs[("GET /bad", "endpoint removed")] is True
    assert msgs[("GET /cats", "endpoint added")] is False
    assert msgs[("GET /pets/{id} query param 'v'", "required parameter added")] is True
    assert msgs[("POST /pets body $.age", "required field added")] is True
    assert msgs[("GET /pets/{id} response 200 $.name", "no longer required (may be absent)")] is True
    assert r["breaking"] == 5  # Pet.name also loosened in POST /pets 201
    assert D.diff(api, api)["total"] == 0


def test_diff_path_rename_is_same_endpoint(api):
    import copy
    new = copy.deepcopy(api)
    E.rename_path(new, "/pets/{id}", "/pets/{petId}")
    assert D.diff(api, new)["total"] == 0


def test_diff_cli_exit_code(tmp_path, api):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    S.save(api, str(old))
    E.remove(api, "get", "/bad")
    S.save(api, str(new))
    assert run("-p", str(new), "diff", str(old)).exit_code == 0
    assert run("-p", str(new), "diff", str(old), "--fail-on-breaking").exit_code == 3
    md = run("diff", str(old), str(new), "--format", "markdown").output
    assert "BREAKING" in md and "endpoint removed" in md


# ── 5. security, tags, composition, examples ────────────────────────
def test_security_schemes_and_requirements(api):
    SEC.add_scheme(api, "oa", "oauth2", flow="clientCredentials", token_url="https://t",
                   scopes=["read=Read"])
    SEC.set_endpoint_security(api, "get", "/pets/{id}", ["bearerAuth+oa:read", "oa"])
    assert api["paths"]["/pets/{id}"]["get"]["security"] == [{"bearerAuth": [], "oa": ["read"]},
                                                             {"oa": []}]
    SEC.set_endpoint_security(api, "get", "/bad", [], none=True)
    assert api["paths"]["/bad"]["get"]["security"] == []
    with pytest.raises(ApidogError):
        SEC.set_endpoint_security(api, "get", "/bad", ["nope"])
    with pytest.raises(ApidogError):
        SEC.remove_scheme(api, "oa")
    SEC.remove_scheme(api, "oa", force=True)
    assert api["paths"]["/pets/{id}"]["get"]["security"] == [{"bearerAuth": []}]
    with pytest.raises(ApidogError):
        SEC.add_scheme(api, "x", "oauth2", flow="clientCredentials")
    api["security"] = [{"ghost": []}]
    assert any("ghost" in e for e in validate(api)["errors"])


def test_tags(api):
    E.update(api, "get", "/bad", tags=["misc"])
    SEC.set_tag(api, "pets", "Pet endpoints")
    assert {t["name"] for t in SEC.list_tags(api)} == {"pets", "misc"}
    assert SEC.rename_tag(api, "misc", "other") == 1
    with pytest.raises(ApidogError):
        SEC.remove_tag(api, "other")
    SEC.remove_tag(api, "other", force=True)
    assert "tags" not in api["paths"]["/bad"]["get"]


def test_schema_composition_and_fields(api):
    SC.add(api, "Cat", ["kind:string:required:enum=cat"])
    SC.add(api, "Dog", ["kind:string:required:enum=dog"])
    sch = SC.add(api, "Animal", one_of=["Cat", "Dog"], discriminator="kind")
    assert sch["discriminator"]["mapping"] == {"cat": "#/components/schemas/Cat",
                                               "dog": "#/components/schemas/Dog"}
    ext = SC.add(api, "BigPet", ["weight:number"], all_of=["Pet"])
    assert ext["allOf"][0] == {"$ref": "#/components/schemas/Pet"}
    SC.set_field(api, "BigPet", "weight:number:required")
    assert ext["allOf"][1]["required"] == ["weight"]
    SC.remove_field(api, "Pet", "name")
    assert api["components"]["schemas"]["Pet"]["required"] == ["id"]
    with pytest.raises(ApidogError):
        SC.set_field(api, "Animal", "x:string")
    with pytest.raises(ApidogError):
        SC.add(api, "Bad", one_of=["Cat"])
    assert check(api, {"$ref": "#/components/schemas/Animal"}, {"kind": "dog"}) == []
    assert check(api, {"$ref": "#/components/schemas/Animal"}, {"kind": "cow"})


def test_examples_replace_single_example(api):
    api["paths"]["/pets/{id}"]["get"]["responses"]["200"]["content"]["application/json"]["example"] = {"id": 1, "name": "a"}
    SEC.add_example(api, "get", "/pets/{id}", "two", {"id": 2, "name": "b"}, summary="Second")
    media = api["paths"]["/pets/{id}"]["get"]["responses"]["200"]["content"]["application/json"]
    assert "example" not in media and set(media["examples"]) == {"default", "two"}
    assert validate(api)["valid"]
    SEC.add_example(api, "post", "/pets", "req", {"name": "x"}, request=True)
    SEC.remove_example(api, "post", "/pets", "req", request=True)
    with pytest.raises(ApidogError):
        SEC.add_example(api, "get", "/pets/{id}", "two", {})


# ── 6. importers, html export, codegen ──────────────────────────────
def test_import_curl():
    s = I.import_curl(I.split_curl_commands(
        "curl -X POST 'https://api.t/v1/users/42/orders?expand=1' -H 'Authorization: Bearer x' "
        "-H 'X-Tenant: a' --data-raw '{\"qty\": 2, \"mail\": \"a@b.io\"}'\n"
        "curl https://api.t/v1/files -F 'doc=@a.pdf' -F 'name=x'\n"
        "curl --get https://api.t/v1/search -d q=cat -u me:pw"))
    op = s["paths"]["/v1/users/{userId}/orders"]["post"]
    assert s["servers"] == [{"url": "https://api.t"}]
    assert {(p["name"], p["in"]) for p in op["parameters"]} == {
        ("userId", "path"), ("expand", "query"), ("X-Tenant", "header")}
    body = op["requestBody"]["content"]["application/json"]
    assert body["schema"]["properties"]["mail"] == {"type": "string", "format": "email"}
    assert op["security"] == [{"bearerAuth": []}]
    form = s["paths"]["/v1/files"]["post"]["requestBody"]["content"]["multipart/form-data"]
    assert form["schema"]["properties"]["doc"]["format"] == "binary"
    search = s["paths"]["/v1/search"]["get"]
    assert search["parameters"][0]["name"] == "q" and search["security"] == [{"basicAuth": []}]
    assert validate(s)["valid"]
    with pytest.raises(ApidogError):
        I.parse_curl("wget http://x")


def test_import_har_and_swagger2():
    har = {"log": {"entries": [
        {"request": {"method": "GET", "url": "https://a.t/api/carts/7", "headers": []},
         "response": {"status": 200, "content": {"mimeType": "application/json",
                                                  "text": '{"id": 7, "items": [{"p": 1.5}]}'}}},
        {"request": {"method": "GET", "url": "https://a.t/app.js", "headers": []},
         "response": {"status": 200, "content": {"mimeType": "text/javascript", "text": ""}}},
        {"request": {"method": "GET", "url": "https://a.t/api/carts/8", "headers": []},
         "response": {"status": 404, "content": {"mimeType": "application/json", "text": "{}"}}}]}}
    s = I.import_har(har)
    assert list(s["paths"]) == ["/api/carts/{cartId}"]
    assert set(s["paths"]["/api/carts/{cartId}"]["get"]["responses"]) == {"200", "404"}
    with pytest.raises(ApidogError):
        I.import_har({"log": {"entries": []}})

    sw = {"swagger": "2.0", "info": {"title": "Old", "version": "1"}, "host": "o.t",
          "basePath": "/v1", "definitions": {"Pet": {"type": "object"}},
          "securityDefinitions": {"o": {"type": "oauth2", "flow": "accessCode",
                                        "authorizationUrl": "https://a", "tokenUrl": "https://t",
                                        "scopes": {}}},
          "paths": {"/pets": {"post": {
              "parameters": [{"in": "body", "name": "b", "required": True,
                              "schema": {"$ref": "#/definitions/Pet"}},
                             {"in": "query", "name": "x", "type": "integer"}],
              "responses": {"200": {"description": "ok",
                                    "schema": {"$ref": "#/definitions/Pet"}}}}}}}
    s3 = I.to_openapi3(sw)
    op = s3["paths"]["/pets"]["post"]
    assert s3["servers"] == [{"url": "https://o.t/v1"}]
    assert op["requestBody"]["content"]["application/json"]["schema"] == \
        {"$ref": "#/components/schemas/Pet"}
    assert op["parameters"][0]["schema"] == {"type": "integer"}
    assert "authorizationCode" in s3["components"]["securitySchemes"]["o"]["flows"]
    assert validate(s3)["valid"]


def test_import_merges_into_open_project(tmp_path, api):
    f = tmp_path / "api.json"
    S.save(api, str(f))
    cmd = "curl https://x.t/pets/5 -H 'Accept: application/json'"
    r = run("--json", "-p", str(f), "import", "curl", cmd)
    assert json.loads(r.output)["endpoints_added"] == ["GET /pets/{petId}"]
    again = run("--json", "-p", str(f), "import", "curl", cmd)
    assert json.loads(again.output)["endpoints_skipped"] == ["GET /pets/{petId}"]
    assert run("-p", str(tmp_path / "new.json"), "import", "curl", cmd).exit_code == 0
    assert S.load(str(tmp_path / "new.json"))["servers"] == [{"url": "https://x.t"}]


def test_html_export_escapes_script(api):
    api["info"]["description"] = "</script><script>alert(1)</script>"
    for ui in docs.UIS:
        page = docs.render_html(api, ui)
        assert page.count("</script>") == page.count("<script")
        assert "\\u003c/script>" in page


def test_codegen_command_and_missing_tool(monkeypatch, api, tmp_path):
    monkeypatch.setattr(codegen.shutil, "which", lambda name: None)
    with pytest.raises(ApidogError, match="not found"):
        codegen.generate(api, "python", str(tmp_path / "o"))
    monkeypatch.setattr(codegen.shutil, "which",
                        lambda name: "/usr/bin/openapi-generator-cli" if name == "openapi-generator-cli" else None)
    r = codegen.generate(api, "python", str(tmp_path / "o"), ["packageName=pets"], dry_run=True)
    assert r["command"][:2] == ["/usr/bin/openapi-generator-cli", "generate"]
    assert r["command"][-1] == "packageName=pets"


# ── 7. docs server ──────────────────────────────────────────────────
def test_docs_server_serves_page_spec_and_mock(tmp_path, api):
    f = tmp_path / "api.json"
    S.save(api, str(f))
    srv = docs.make_server(api, "127.0.0.1", 0, spec_loader=lambda: S.load(str(f)))
    docs.serve_in_thread(srv)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "createApiReference" in page and "<title>Pets</title>" in page
        spec = json.loads(urllib.request.urlopen(base + "/openapi.json").read())
        assert spec["servers"][0]["url"] == base + "/mock"
        body = json.loads(urllib.request.urlopen(base + "/mock/pets/3").read())
        assert set(body) == {"id", "name"}
        api["info"]["title"] = "Renamed"
        S.save(api, str(f))
        assert "<title>Renamed</title>" in urllib.request.urlopen(base + "/").read().decode()
        req = urllib.request.Request(base + "/mock/pets", method="OPTIONS",
                                     headers={"Access-Control-Request-Method": "POST"})
        resp = urllib.request.urlopen(req)
        assert resp.status == 204 and resp.headers["Access-Control-Allow-Origin"] == "*"
    finally:
        srv.shutdown()
        srv.server_close()
