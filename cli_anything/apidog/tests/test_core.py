import json
import pytest
from cli_anything.apidog.core import spec as S, endpoints as E, schemas as SC, convert as C, mock as M
from cli_anything.apidog.core.validate import validate
from cli_anything.apidog.core.spec import ApidogError


@pytest.fixture
def api():
    s = S.new_spec("Pets", server="http://x.test")
    SC.add(s, "Pet", ["id:integer:required", "name:string:required", "owner:$Owner"])
    SC.add(s, "Owner", ["email:string"])
    E.add(s, "get", "/pets/{id}", summary="Get", tags=["pets"], operation_id="getPet",
          responses=["200:OK:Pet", "404:Missing"])
    E.add(s, "post", "/pets", summary="Create", body_schema="Pet", responses=["201:Created:Pet"],
          params=["dry:query:boolean:required"])
    return s


def test_roundtrip_json_yaml(tmp_path, api):
    for name in ("a.json", "a.yaml"):
        p = tmp_path / name
        S.save(api, str(p))
        assert S.load(str(p)) == api


def test_load_errors(tmp_path):
    with pytest.raises(ApidogError):
        S.load(str(tmp_path / "nope.json"))
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ApidogError):
        S.load(str(bad))
    notapi = tmp_path / "x.json"
    notapi.write_text("{}")
    with pytest.raises(ApidogError):
        S.load(str(notapi))


def test_auto_path_param(api):
    p = api["paths"]["/pets/{id}"]["get"]["parameters"]
    assert p[0]["name"] == "id" and p[0]["required"] is True


def test_add_duplicate_and_force(api):
    with pytest.raises(ApidogError):
        E.add(api, "get", "/pets/{id}")
    E.add(api, "get", "/pets/{id}", summary="New", force=True)
    assert api["paths"]["/pets/{id}"]["get"]["summary"] == "New"


def test_add_validation(api):
    with pytest.raises(ApidogError):
        E.add(api, "fetch", "/x")
    with pytest.raises(ApidogError):
        E.add(api, "get", "x")
    with pytest.raises(ApidogError):
        E.add(api, "post", "/x", body_schema="Nope")
    with pytest.raises(ApidogError):
        E.add(api, "get", "/x", responses=["abc:bad"])


def test_remove_cleans_path(api):
    E.remove(api, "get", "/pets/{id}")
    assert "/pets/{id}" not in api["paths"]
    with pytest.raises(ApidogError):
        E.remove(api, "get", "/pets/{id}")


def test_update_and_rename(api):
    E.update(api, "get", "/pets/{id}", summary="S2", deprecated=True)
    assert api["paths"]["/pets/{id}"]["get"]["deprecated"] is True
    E.update(api, "get", "/pets/{id}", deprecated=False)
    assert "deprecated" not in api["paths"]["/pets/{id}"]["get"]
    E.rename_path(api, "/pets", "/animals")
    assert "/animals" in api["paths"]
    with pytest.raises(ApidogError):
        E.rename_path(api, "/animals", "/pets/{id}")


def test_list_filters(api):
    assert len(E.list_endpoints(api)) == 2
    assert len(E.list_endpoints(api, tag="pets")) == 1
    assert len(E.list_endpoints(api, query="create")) == 1


def test_schema_remove_blocked(api):
    with pytest.raises(ApidogError):
        SC.remove(api, "Pet")
    with pytest.raises(ApidogError):
        SC.remove(api, "Owner")  # referenced by Pet
    SC.remove(api, "Owner", force=True)
    assert "Owner" not in api["components"]["schemas"]


def test_schema_bad_input(api):
    with pytest.raises(ApidogError):
        SC.add(api, "X", ["a:wat"])
    with pytest.raises(ApidogError):
        SC.add(api, "X", json_def="[1]")
    with pytest.raises(ApidogError):
        SC.add(api, "Pet", ["a:string"])


def test_validate_clean_and_errors(api):
    assert validate(api)["valid"]
    api["paths"]["/bad/{x}"] = {"get": {"responses": {}}}
    r = validate(api)
    assert not r["valid"]
    assert any("'x' is not declared" in e for e in r["errors"])
    assert any("no responses" in e for e in r["errors"])


def test_validate_dup_opid_and_ref(api):
    E.add(api, "get", "/b", operation_id="getPet", responses=["200:OK"])
    api["components"]["schemas"]["Pet"]["properties"]["x"] = {"$ref": "#/components/schemas/Ghost"}
    errs = validate(api)["errors"]
    assert any("duplicate operationId" in e for e in errs)
    assert any("Ghost" in e for e in errs)


def test_validate_unused_schema_warning(api):
    SC.add(api, "Lonely", ["a:string"])
    assert any("Lonely" in w for w in validate(api)["warnings"])


def test_postman_export(api):
    pm = C.to_postman(api)
    assert pm["info"]["schema"].endswith("collection.json")
    assert pm["variable"][0]["value"] == "http://x.test"
    names = [i["name"] for i in pm["item"]]
    assert "pets" in names and "Default" in names


def test_postman_import_roundtrip(api):
    back = C.import_postman(C.to_postman(api))
    assert len(list(S.iter_operations(back))) == 2
    assert "/pets/{id}" in back["paths"]


def test_import_postman_rejects(api):
    with pytest.raises(ApidogError):
        C.import_postman({"nope": 1})


def test_curl_and_markdown(api):
    cmds = {c["method"]: c["command"] for c in C.to_curl(api)}
    assert "<id>" in cmds["GET"] and "http://x.test" in cmds["GET"]
    assert "-d" in cmds["POST"] and "dry=<dry>" in cmds["POST"]
    md = C.to_markdown(api)
    assert "## GET /pets/{id}" in md and "### Pet" in md


def test_sample_generation(api):
    s = M.sample_from_schema(api, {"$ref": "#/components/schemas/Pet"})
    assert s == {"id": 0, "name": "string", "owner": {"email": "string"}}


def test_sample_recursion_guard():
    s = S.new_spec("T")
    SC.add(s, "Node", json_def=json.dumps({"type": "object", "properties": {
        "next": {"$ref": "#/components/schemas/Node"}, "v": {"type": "integer"}}}))
    assert M.sample_from_schema(s, {"$ref": "#/components/schemas/Node"}) == {"next": {"next": None, "v": 0}, "v": 0} \
        or M.sample_from_schema(s, {"$ref": "#/components/schemas/Node"})["v"] == 0


def test_mock_respond(api):
    r = M.respond(api, "GET", "/pets/42")
    assert r["status"] == 200 and r["params"] == {"id": "42"}
    assert M.respond(api, "GET", "/pets/42", "404")["status"] == 404
    assert M.respond(api, "GET", "/nothing")["status"] == 404
    assert M.respond(api, "POST", "/pets")["status"] == 201


def test_mock_exact_beats_template():
    s = S.new_spec("T")
    E.add(s, "get", "/u/{id}", responses=["200:tpl"])
    E.add(s, "get", "/u/me", responses=["202:exact"])
    assert M.respond(s, "GET", "/u/me")["status"] == 202
    assert M.respond(s, "GET", "/u/5")["status"] == 200


def test_session_undo_redo(tmp_path):
    ses = S.Session()
    ses.create(S.new_spec("T"), str(tmp_path / "t.json"))
    ses.snapshot()
    E.add(ses.spec, "get", "/a")
    ses.commit("add")
    ses.undo()
    assert "/a" not in S.load(ses.path)["paths"]
    ses.redo()
    assert "/a" in S.load(ses.path)["paths"]
    with pytest.raises(ApidogError):
        ses.redo()


# ── regression: arrays always carry `items` ──────────────────────────
def test_array_field_has_items(api):
    SC.add(api, "Box", ["tags:array", "ids:array<integer>", "pets:array<$Pet>",
                        "grid:array<array<number>>"])
    props = api["components"]["schemas"]["Box"]["properties"]
    assert props["tags"] == {"type": "array", "items": {}}
    assert props["ids"]["items"] == {"type": "integer"}
    assert props["pets"]["items"] == {"$ref": "#/components/schemas/Pet"}
    assert props["grid"]["items"]["items"] == {"type": "number"}
    with pytest.raises(ApidogError):
        SC.add(api, "Bad", ["x:array<nope>"])


def test_array_param_has_items(api):
    E.add(api, "get", "/search", params=["ids:query:array<integer>"])
    p = api["paths"]["/search"]["get"]["parameters"][0]
    assert p["schema"] == {"type": "array", "items": {"type": "integer"}}
    with pytest.raises(ApidogError):
        E.add(api, "get", "/s2", params=["x:query:$Pet"])


def test_validate_flags_array_without_items(api):
    api["components"]["schemas"]["Pet"]["properties"]["tags"] = {"type": "array"}
    api["components"]["schemas"]["Pet"]["example"] = {"type": "array"}  # data, ignored
    r = validate(api)
    assert not r["valid"]
    assert [e for e in r["errors"] if "no 'items'" in e] == [
        "#/components/schemas/Pet/properties/tags: array schema has no 'items'"]


def test_validate_swagger2_message():
    r = validate({"swagger": "2.0", "info": {"title": "a", "version": "1"}, "paths": {}})
    assert not r["valid"] and "Swagger 2.0" in r["errors"][0]


# ── regression: rename-path keeps path params in sync ───────────────
def test_rename_path_renames_params(api):
    api["paths"]["/pets/{id}"]["get"]["parameters"][0]["schema"] = {"type": "integer"}
    E.rename_path(api, "/pets/{id}", "/pets/{petId}")
    p = api["paths"]["/pets/{petId}"]["get"]["parameters"]
    assert [x["name"] for x in p] == ["petId"] and p[0]["schema"] == {"type": "integer"}
    assert validate(api)["valid"]


def test_rename_path_adds_and_drops_params(api):
    E.rename_path(api, "/pets/{id}", "/owners/{ownerId}/pets/{petId}")
    names = [x["name"] for x in api["paths"]["/owners/{ownerId}/pets/{petId}"]["get"]["parameters"]]
    assert sorted(names) == ["ownerId", "petId"]
    assert validate(api)["valid"]
    E.rename_path(api, "/owners/{ownerId}/pets/{petId}", "/pets/all")
    assert "parameters" not in api["paths"]["/pets/all"]["get"]
    assert validate(api)["valid"]


def test_rename_path_path_level_params(api):
    item = api["paths"]["/pets/{id}"]
    item["parameters"] = item["get"].pop("parameters")
    E.rename_path(api, "/pets/{id}", "/pets/{petId}")
    item = api["paths"]["/pets/{petId}"]
    assert item["parameters"][0]["name"] == "petId" and "parameters" not in item["get"]
    assert validate(api)["valid"]


# ── field / param attributes ─────────────────────────────────────────
def test_field_attributes(api):
    SC.add(api, "User", [
        "email:string:required:format=email:desc=Login: primary email",
        "status:string:enum=active|banned:default=active",
        "age:integer:min=0:max=150:example=30",
        "name:string:min=1:max=50:nullable",
        "ids:array<integer>:min=1:enum=1|2",
        "pet:$Pet:desc=Owned pet",
    ])
    sch = api["components"]["schemas"]["User"]
    p = sch["properties"]
    assert sch["required"] == ["email"]
    assert p["email"] == {"type": "string", "format": "email", "description": "Login: primary email"}
    assert p["status"] == {"type": "string", "enum": ["active", "banned"], "default": "active"}
    assert p["age"] == {"type": "integer", "minimum": 0, "maximum": 150, "example": 30}
    assert p["name"] == {"type": "string", "minLength": 1, "maxLength": 50, "nullable": True}
    assert p["ids"] == {"type": "array", "items": {"type": "integer", "enum": [1, 2]}, "minItems": 1}
    assert p["pet"] == {"allOf": [{"$ref": "#/components/schemas/Pet"}], "description": "Owned pet"}
    assert SC.used_by(api, "Pet") >= 1
    assert validate(api)["valid"]


def test_field_attribute_errors(api):
    for bad in ["n:integer:example=abc", "n:string:colour=red", "n:boolean:min=1",
                "n:boolean:default=yes"]:
        with pytest.raises(ApidogError):
            SC.add(api, "Bad", [bad], force=True)


def test_param_attributes(api):
    E.add(api, "get", "/users", params=[
        "q:query:string:desc=Search text:example=bob",
        "limit:query:integer:min=1:max=100:default=20",
        "role:query::required:enum=admin|user",
        "x-trace:header:desc=Trace id"])
    ps = {p["name"]: p for p in api["paths"]["/users"]["get"]["parameters"]}
    assert ps["q"]["description"] == "Search text" and ps["q"]["example"] == "bob"
    assert ps["q"]["schema"] == {"type": "string"}
    assert ps["limit"]["schema"] == {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}
    assert ps["role"]["required"] is True and ps["role"]["schema"]["enum"] == ["admin", "user"]
    assert ps["x-trace"]["schema"] == {"type": "string"}


# ── edit endpoints in place ──────────────────────────────────────────
def test_set_and_remove_param(api):
    E.set_param(api, "post", "/pets", "dry:query:boolean")      # replace, now optional
    E.set_param(api, "post", "/pets", "page:query:integer")     # append
    ps = api["paths"]["/pets"]["post"]["parameters"]
    assert [(p["name"], p["required"]) for p in ps] == [("dry", False), ("page", False)]
    E.set_param(api, "get", "/pets/{id}", "id:path:integer:desc=Pet id")
    p = api["paths"]["/pets/{id}"]["get"]["parameters"]
    assert len(p) == 1 and p[0]["schema"] == {"type": "integer"}
    with pytest.raises(ApidogError):
        E.set_param(api, "get", "/pets/{id}", "other:path")      # not in template
    with pytest.raises(ApidogError):
        E.remove_param(api, "get", "/pets/{id}", "id")           # part of the path
    with pytest.raises(ApidogError):
        E.remove_param(api, "post", "/pets", "nope")
    E.remove_param(api, "post", "/pets", "dry")
    E.remove_param(api, "post", "/pets", "page", "query")
    assert "parameters" not in api["paths"]["/pets"]["post"]


def test_remove_param_ambiguous(api):
    E.set_param(api, "post", "/pets", "v:query")
    E.set_param(api, "post", "/pets", "v:header")
    with pytest.raises(ApidogError):
        E.remove_param(api, "post", "/pets", "v")
    E.remove_param(api, "post", "/pets", "v", "header")


def test_set_and_remove_body(api):
    body = E.set_body(api, "get", "/pets/{id}", "array<$Pet>", required=False)
    assert body == {"required": False, "content": {"application/json": {
        "schema": {"type": "array", "items": {"$ref": "#/components/schemas/Pet"}}}}}
    E.set_body(api, "post", "/pets", "Owner", "multipart/form-data")
    assert list(api["paths"]["/pets"]["post"]["requestBody"]["content"]) == ["multipart/form-data"]
    for bad in ("Ghost", "array<$Ghost>"):
        with pytest.raises(ApidogError):
            E.set_body(api, "post", "/pets", bad)
    E.remove_body(api, "post", "/pets")
    with pytest.raises(ApidogError):
        E.remove_body(api, "post", "/pets")
    assert validate(api)["valid"]


def test_set_and_remove_response(api):
    E.set_response(api, "get", "/pets/{id}", "404:Not found: no pet:Owner")
    r = api["paths"]["/pets/{id}"]["get"]["responses"]["404"]
    assert r["description"] == "Not found: no pet"
    assert r["content"]["application/json"]["schema"]["$ref"].endswith("/Owner")
    E.set_response(api, "get", "/pets/{id}", "409:Conflict: try later")
    assert api["paths"]["/pets/{id}"]["get"]["responses"]["409"] == {
        "description": "Conflict: try later"}
    E.set_response(api, "get", "/pets/{id}", "200:List:array<$Pet>")
    assert r is not api["paths"]["/pets/{id}"]["get"]["responses"]["200"]
    with pytest.raises(ApidogError):
        E.set_response(api, "get", "/pets/{id}", "500:Err:Ghost")
    E.remove_response(api, "get", "/pets/{id}", "404")
    E.remove_response(api, "get", "/pets/{id}", "200")
    with pytest.raises(ApidogError):
        E.remove_response(api, "post", "/pets", "201")          # last one
    with pytest.raises(ApidogError):
        E.remove_response(api, "post", "/pets", "418")


def test_number_example_keeps_integers(api):
    SC.add(api, "Price", ["amount:number:example=59000:min=0", "rate:number:example=1.5"])
    p = api["components"]["schemas"]["Price"]["properties"]
    assert p["amount"]["example"] == 59000 and isinstance(p["amount"]["example"], int)
    assert p["rate"]["example"] == 1.5
