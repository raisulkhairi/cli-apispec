import json
import os

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from cli_anything.apidog import browse_ui as UI
from cli_anything.apidog.core import browse as B, endpoints as E, schemas as SC, spec as S
from cli_anything.apidog.core.validate import validate

DOWN, UP, ENTER, LEFT = "\x1b[B", "\x1b[A", "\r", "\x1b[D"


@pytest.fixture
def shop():
    s = S.new_spec("Shop", server="http://localhost:3000")
    SC.add(s, "Product", ["id:integer:required", "name:string:required:example=Mug"])
    E.add(s, "get", "/products", summary="Get products", operation_id="getProducts",
          tags=["Products"], params=["page:query:integer:min=1",
                                     "q:query:string:required:desc=Search text",
                                     "X-Tenant:header::required"],
          responses=["200:success get products:array<$Product>", "404:products empty"])
    E.add(s, "post", "/products/{id}", summary="Update", body_schema="Product",
          responses=["204:Updated"])
    s["components"]["securitySchemes"] = {"bearerAuth": {"type": "http", "scheme": "bearer"}}
    s["security"] = [{"bearerAuth": []}]
    return s


# ── discovery ────────────────────────────────────────────────────────
def test_discover_specs(tmp_path):
    (tmp_path / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "node_modules" / "x" / "openapi.json").write_text('{"openapi": "3.0.0"}')
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "openapi.yaml").write_text("openapi: 3.0.3\ninfo: {}\n")
    (tmp_path / "petstore.json").write_text('{"info": {}, "openapi": "3.1.0"}')
    (tmp_path / "package.json").write_text('{"openapi": "3.0.0"}')
    (tmp_path / "other.yaml").write_text("name: x\n")
    (tmp_path / "swagger.json").write_text('{"swagger": "2.0"}')
    found = [os.path.relpath(f, tmp_path) for f in B.discover_specs(str(tmp_path))]
    assert found == [os.path.join("docs", "openapi.yaml"), "petstore.json"]
    assert B.discover_specs(str(tmp_path / "docs")) == [str(tmp_path / "docs" / "openapi.yaml")]


# ── list and detail ──────────────────────────────────────────────────
def test_rows(shop):
    rows = B.endpoint_rows(shop)
    assert [r["label"] for r in rows] == ["GET    - /products [200, 404]",
                                          "POST   - /products/{id} [204]"]
    assert [r["label"] for r in B.response_rows(shop, "GET", "/products")] == [
        "200 - success get products", "404 - products empty"]


def test_detail(shop):
    d = B.detail(shop, "GET", "/products", "200")
    assert d["url"] == "http://localhost:3000/products"
    assert [q["name"] for q in d["query_params"]] == ["page", "q"]
    assert d["query_params"][0]["notes"] == ["min 1"]
    assert d["headers"][0] == {"name": "Authorization", "value": "Bearer <token>", "via": "bearerAuth"}
    assert d["headers"][1]["name"] == "X-Tenant" and d["headers"][1]["required"]
    assert d["response"]["body"]["type"] == "array<Product>"
    assert d["response"]["body"]["sample"] == [{"id": 0, "name": "Mug"}]
    assert "'http://localhost:3000/products?q=<q>'" in d["curl"]
    assert "-H 'Authorization: Bearer <token>'" in d["curl"]
    page = B.render_detail(d)
    for part in ("URL", "QUERY PARAMS", "REQUEST HEADERS", "REQUEST BODY", "RESPONSE 200",
                 "CURL", '"name": "Mug"', "Search text"):
        assert part in page
    post = B.detail(shop, "POST", "/products/{id}", "204")
    assert post["body"]["type"] == "Product" and post["body"]["required"]
    assert post["path_params"][0]["name"] == "id"
    assert "-d '{\"id\": 0, \"name\": \"Mug\"}'" in post["curl"]
    assert "(no body)" in B.render_detail(post)
    with pytest.raises(Exception):
        B.detail(shop, "GET", "/products", "500")


def test_detail_resolves_refs_and_op_security(shop):
    shop["components"]["parameters"] = {"Limit": {"name": "limit", "in": "query",
                                                  "schema": {"type": "integer"}}}
    shop["paths"]["/products"]["get"]["parameters"].append({"$ref": "#/components/parameters/Limit"})
    shop["paths"]["/products"]["get"]["security"] = []
    d = B.detail(shop, "GET", "/products", "404")
    assert "limit" in [q["name"] for q in d["query_params"]]
    assert [h["name"] for h in d["headers"]] == ["X-Tenant"]
    assert d["response"]["body"] is None


def test_render_list(shop):
    out = B.render_list(shop)
    assert "GET    - /products [200, 404]  Get products" in out
    assert "    404 - products empty" in out
    assert B.render_list(S.new_spec("x")) == "(no endpoints yet)"


# ── wizard helpers ───────────────────────────────────────────────────
def test_suggestions(shop):
    assert B.suggest_path("Get products") == "/products"
    assert B.suggest_path("Get product by id") == "/product/{id}"
    assert B.suggest_path("Create order item") == "/order-item"
    assert B.suggest_operation_id(shop, "Get products") == "getProducts2"
    assert B.suggest_operation_id(shop, "delete product") == "deleteProduct"
    assert B.default_description("200", "Get products") == "success get products"
    assert B.default_description("404", "x") == "Not Found"
    assert B.validate_path("products", "GET", shop) == "Path must start with /"
    assert "already exists" in B.validate_path("/products", "GET", shop)
    assert B.validate_path("/products", "DELETE", shop) is None


def test_apply_draft(shop):
    draft = {"name": "Create order", "method": "POST", "path": "/orders/{shopId}",
             "tag": "Orders", "operation_id": "createOrder",
             "params": [{"name": "shopId", "in": "path", "type": "integer", "required": True},
                        {"name": "X-Key", "in": "header", "type": "string", "required": True,
                         "description": "Key: secret"}],
             "new_schemas": {"Order": [{"name": "id", "type": "integer", "required": True},
                                       {"name": "items", "type": "array<$Product>", "required": False}]},
             "body": {"schema": "Order", "array": False, "content_type": "application/json"},
             "responses": [{"code": "201", "description": "order: created", "schema": "Order",
                            "array": False},
                           {"code": "422", "description": "invalid", "schema": None}]}
    op = B.apply_draft(shop, draft)
    assert op["tags"] == ["Orders"] and op["operationId"] == "createOrder"
    assert op["parameters"][0]["schema"] == {"type": "integer"}
    assert op["parameters"][1]["description"] == "Key: secret"
    assert op["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/Order")
    assert op["responses"]["201"]["description"] == "order: created"
    assert op["responses"]["422"] == {"description": "invalid"}
    assert shop["components"]["schemas"]["Order"]["properties"]["items"]["items"]["$ref"].endswith("/Product")
    assert validate(shop)["valid"]


# ── TUI through piped keystrokes ─────────────────────────────────────
@pytest.fixture
def keys():
    with create_pipe_input() as inp:
        UI.IO.update(input=inp, output=DummyOutput())
        yield inp
    UI.IO.clear()


def test_select_moves_filters_and_goes_back(keys):
    keys.send_text(DOWN + DOWN + UP + ENTER)
    assert UI.select("t", ["a", "b", "c"]) == 1
    keys.send_text("/c" + ENTER)
    assert UI.select("t", ["apple", "banana", "cherry"]) == 2
    keys.send_text(LEFT)
    with pytest.raises(UI.Back):
        UI.select("t", ["a"])
    keys.send_text("q")
    with pytest.raises(UI.Quit):
        UI.select("t", ["a"])


def test_text_validates_and_defaults(keys):
    keys.send_text("bad\r" + "\x7f" * 3 + "/ok\r")
    assert UI.text("Path", check=lambda v: None if v.startswith("/") else "need /") == "/ok"
    keys.send_text(ENTER)
    assert UI.text("Path", "/default") == "/default"
    keys.send_text("/typed" + ENTER)
    assert UI.text("Path", "/default") == "/typed"


def test_list_flow_reaches_detail(keys, shop, tmp_path, monkeypatch):
    f = tmp_path / "openapi.json"
    S.save(shop, str(f))
    shown = []
    monkeypatch.setattr(UI, "pager", lambda body, **kw: shown.append(body))
    # endpoint list: Enter on GET /products; responses: ↓ Enter on 404; then back twice
    keys.send_text(ENTER + DOWN + ENTER + LEFT + LEFT)
    UI.list_flow(UI.Project(str(f)))
    assert len(shown) == 1 and "RESPONSE 404" in shown[0] and "products empty" in shown[0]


def test_create_flow_end_to_end(keys, shop, tmp_path, monkeypatch):
    f = tmp_path / "openapi.json"
    S.save(shop, str(f))
    monkeypatch.setattr(UI, "pager", lambda body, **kw: None)
    seq = [
        "Get product by id" + ENTER,        # name
        ENTER,                              # method GET
        ENTER,                              # path /product/{id} (suggested)
        DOWN + ENTER,                       # tag: Products
        ENTER,                              # {id} type: integer (default for *id)
        DOWN + ENTER,                       # request: + Query param
        "fields" + ENTER, ENTER, DOWN + ENTER, ENTER,   # string, optional, no desc
        ENTER,                              # Continue to responses
        ENTER,                              # first response: 200
        ENTER,                              # description default
        DOWN + ENTER,                       # body: Product
        DOWN + ENTER,                       # not an array
        DOWN + ENTER,                       # + Add response
        ENTER,                              # 404 preselected
        "product not found" + ENTER,
        ENTER,                              # (no body)
        ENTER,                              # Review & save
        ENTER,                              # Save
    ]
    keys.send_text("".join(seq))
    project = UI.Project(str(f))
    UI.create_flow(project)
    saved = json.loads(f.read_text())
    op = saved["paths"]["/product/{id}"]["get"]
    assert op["summary"] == "Get product by id" and op["tags"] == ["Products"]
    assert op["operationId"] == "getProductById"
    assert [(p["name"], p["in"], p["schema"]["type"]) for p in op["parameters"]] == [
        ("id", "path", "integer"), ("fields", "query", "string")]
    assert op["responses"]["200"]["description"] == "success get product by id"
    assert op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/Product")
    assert op["responses"]["404"] == {"description": "product not found"}
    assert validate(saved)["valid"]


def test_create_flow_new_spec_and_schema(keys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(UI, "pager", lambda body, **kw: None)
    seq = [
        ENTER, "Shop API" + ENTER, ENTER,   # openapi.yaml, title, default server
        "Create product" + ENTER,
        DOWN + ENTER,                       # POST
        "/products" + ENTER,                # path: typing replaces the suggested /product
        DOWN + DOWN + ENTER, "Catalog" + ENTER,   # + New tag
        DOWN + DOWN + DOWN + ENTER,         # + Request body
        DOWN + ENTER,                       # + New schema (options: no body, + New schema)
        "Product" + ENTER,
        "name" + ENTER, ENTER, ENTER,       # string, required
        "price" + ENTER, DOWN + DOWN + ENTER, ENTER,   # number, required
        ENTER,                              # empty field name: finish
        DOWN + ENTER,                       # not an array
        ENTER,                              # application/json
        ENTER,                              # Continue to responses
        ENTER, ENTER,                       # 201 preselected, default description
        DOWN + ENTER, DOWN + ENTER,         # body Product, not array
        ENTER, ENTER,                       # Review & save, Save
    ]
    keys.send_text("".join(seq))
    UI.create_flow(UI.Project(None))
    saved = S.load(str(tmp_path / "openapi.yaml"))
    assert saved["info"]["title"] == "Shop API"
    assert saved["servers"] == [{"url": "http://localhost:3000"}]
    assert saved["components"]["schemas"]["Product"] == {
        "type": "object", "properties": {"name": {"type": "string"}, "price": {"type": "number"}},
        "required": ["name", "price"]}
    op = saved["paths"]["/products"]["post"]
    assert op["tags"] == ["Catalog"]
    assert op["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/Product")
    assert list(op["responses"]) == ["201"]
    assert validate(saved)["valid"]


def test_plain_mode(shop, tmp_path, monkeypatch):
    from click.testing import CliRunner
    S.save(shop, str(tmp_path / "openapi.json"))
    monkeypatch.chdir(tmp_path)
    r = CliRunner().invoke(UI.main, [])
    assert r.exit_code == 0 and "GET    - /products [200, 404]" in r.output
    r = CliRunner().invoke(UI.main, ["--detail", "GET", "/products", "404"])
    assert r.exit_code == 0 and "RESPONSE 404" in r.output
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)
    r = CliRunner().invoke(UI.main, [])
    assert r.exit_code == 1 and "No OpenAPI 3 file" in r.output
