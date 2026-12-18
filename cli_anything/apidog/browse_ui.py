"""`cli-apispec`: interactive API browser and creator for the OpenAPI spec of the
project in the current folder.

    cli-apispec              menu: Create API / List API
    cli-apispec -p FILE      use this spec instead of searching the folder
    cli-apispec --list       print endpoints and responses (no TUI; also used when
                             stdout is not a terminal)

Keys: ↑/↓ move, Enter select, Esc/←/Backspace back, / search, q quit.
"""

import copy
import os
import re
import sys

import click
from prompt_toolkit import PromptSession, print_formatted_text
from prompt_toolkit.application import Application, get_app
from prompt_toolkit.filters import to_filter
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style
from prompt_toolkit.validation import ValidationError, Validator
from prompt_toolkit.widgets import TextArea

from cli_anything.apidog.core import browse, spec as spec_mod
from cli_anything.apidog.core.spec import ApidogError, iter_operations
from cli_anything.apidog.core.validate import validate

# Tests inject {"input": pipe_input, "output": DummyOutput()} here.
IO: dict = {}

STYLE = Style.from_dict({
    "title": "bold",
    "dim": "#7f848e",
    "row-active": "noreverse bg:#2c313a bold",  # not "selected": built-in, means reverse
    "pointer": "#61afef bold",
    "filter": "#e5c07b",
    "get": "#61afef bold", "post": "#98c379 bold", "put": "#e5c07b bold",
    "patch": "#c678dd bold", "delete": "#e06c75 bold", "other": "#abb2bf bold",
    "c2": "#98c379 bold", "c3": "#56b6c2 bold", "c4": "#e5c07b bold", "c5": "#e06c75 bold",
    "ok": "#98c379", "warn": "#e5c07b", "err": "#e06c75",
})
_METHOD_RE = re.compile(r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE)\b")
_CODE_RE = re.compile(r"^([1-5])(\d\d|XX)\b")


class Back(Exception):
    """User pressed Esc/←/Backspace: go one step back."""


class Quit(Exception):
    """User pressed q or Ctrl-C on a list: leave the program."""


def _fragments(label: str, extra: str = "") -> list:
    m = _METHOD_RE.match(label)
    if m:
        cls = m.group(1).lower() if m.group(1).lower() in ("get", "post", "put", "patch",
                                                             "delete") else "other"
        return [(f"{extra} class:{cls}", m.group(0)), (extra, label[m.end():])]
    m = _CODE_RE.match(label)
    if m:
        return [(f"{extra} class:c{m.group(1)}", m.group(0)), (extra, label[m.end():])]
    return [(extra, label)]


def notice(text: str, kind: str = "dim"):
    print_formatted_text(FormattedText([(f"class:{kind}", text)]), style=STYLE,
                         output=IO.get("output"))


# ── widgets ──────────────────────────────────────────────────────────
def select(title: str, items: list, subtitle: str = "", index: int = 0,
           hint: str = "↑↓ move · Enter select · / search · Esc back · q quit") -> int:
    """Arrow-key list. Returns the chosen index into `items`."""
    if not items:
        raise ApidogError("Nothing to choose from")
    state = {"cursor": min(max(index, 0), len(items) - 1), "filter": "", "filtering": False}

    def visible() -> list:
        f = state["filter"].lower()
        return [i for i, it in enumerate(items) if f in it.lower()] if f else list(range(len(items)))

    def clamp():
        vis = visible()
        if vis and state["cursor"] not in vis:
            state["cursor"] = vis[0]

    def move(step: int):
        vis = visible()
        if not vis:
            return
        pos = vis.index(state["cursor"]) if state["cursor"] in vis else 0
        state["cursor"] = vis[max(0, min(len(vis) - 1, pos + step))]

    def render():
        vis = visible()
        try:
            rows = get_app().output.get_size().rows
        except Exception:
            rows = 24
        room = max(3, rows - 6 - (1 if subtitle else 0))
        pos = vis.index(state["cursor"]) if state["cursor"] in vis else 0
        start = max(0, min(pos - room // 2, len(vis) - room))
        shown = vis[start:start + room]
        out = [("class:title", f" {title}\n")]
        if subtitle:
            out.append(("class:dim", f" {subtitle}\n"))
        if state["filtering"] or state["filter"]:
            out.append(("class:filter", f" / {state['filter']}▏\n"))
        if start > 0:
            out.append(("class:dim", f"   ↑ {start} more\n"))
        for i in shown:
            if i == state["cursor"]:
                out.append(("class:row-active class:pointer", " ❯ "))
                out += _fragments(items[i], "class:row-active")
            else:
                out.append(("", "   "))
                out += _fragments(items[i])
            out.append(("", "\n"))
        if not vis:
            out.append(("class:dim", "   (no match)\n"))
        rest = len(vis) - start - len(shown)
        if rest > 0:
            out.append(("class:dim", f"   ↓ {rest} more\n"))
        out.append(("class:dim", f" {hint}"))
        return out

    kb = KeyBindings()

    @kb.add("up")
    def _(e):
        move(-1)

    @kb.add("down")
    def _(e):
        move(1)

    @kb.add("pageup")
    def _(e):
        move(-10)

    @kb.add("pagedown")
    def _(e):
        move(10)

    @kb.add("home")
    def _(e):
        move(-len(items))

    @kb.add("end")
    def _(e):
        move(len(items))

    @kb.add("enter")
    def _(e):
        if state["cursor"] in visible():
            e.app.exit(result=state["cursor"])

    @kb.add("escape", eager=True)
    def _(e):
        if state["filtering"] or state["filter"]:
            state.update(filter="", filtering=False)
        else:
            e.app.exit(exception=Back())

    @kb.add("left")
    def _(e):
        e.app.exit(exception=Back())

    @kb.add("backspace")
    def _(e):
        if state["filter"]:
            state["filter"] = state["filter"][:-1]
            clamp()
        elif state["filtering"]:
            state["filtering"] = False
        else:
            e.app.exit(exception=Back())

    @kb.add("c-c")
    def _(e):
        e.app.exit(exception=Quit())

    @kb.add("<any>")
    def _(e):
        ch = e.data
        if not ch or not ch.isprintable():
            return
        if state["filtering"]:
            state["filter"] += ch
            clamp()
        elif ch == "/":
            state["filtering"] = True
        elif ch == "q":
            e.app.exit(exception=Quit())
        elif ch in "jk":
            move(1 if ch == "j" else -1)

    app = Application(layout=Layout(Window(FormattedTextControl(render), wrap_lines=False, always_hide_cursor=True)),
                      key_bindings=kb, style=STYLE, full_screen=False, erase_when_done=True,
                      **IO)
    app.ttimeoutlen = 0.05
    return app.run()


def confirm(question: str, default: bool = True) -> bool:
    opts = ["Yes", "No"]
    return select(question, opts, index=0 if default else 1,
                  hint="↑↓ move · Enter select · Esc back") == 0


def text(label: str, default: str = "", check=None, allow_empty: bool = False,
         help_text: str = "") -> str:
    """One-line input. `default` shows as a dim placeholder: Enter keeps it, typing
    replaces it. `check(value)` returns an error message or None. Esc goes back."""
    kb = KeyBindings()

    @kb.add("escape", eager=True)
    def _(e):
        e.app.exit(exception=Back())

    def _valid(raw: str):
        value = raw.strip() or default
        if not value and not allow_empty:
            raise ValidationError(cursor_position=len(raw), message="Required")
        if value and check:
            err = check(value)
            if err:
                raise ValidationError(cursor_position=len(raw), message=err)

    class _Check(Validator):
        def validate(self, document):
            _valid(document.text)

    validator = _Check()
    message = [("class:title", f" {label}"), ("class:dim", f"  {help_text}" if help_text else ""),
               ("", "\n ❯ ")]
    session = PromptSession(key_bindings=kb, style=STYLE, erase_when_done=True, **IO)
    session.app.ttimeoutlen = 0.05
    try:
        answer = session.prompt(message, validator=validator, validate_while_typing=False,
                                placeholder=[("class:dim", default)] if default else None)
        return answer.strip() or default
    except KeyboardInterrupt:
        raise Back()


def pager(body: str, hint: str = "↑↓ PgUp/PgDn scroll · Esc/Enter/q back"):
    area = TextArea(text=body, read_only=True, scrollbar=True, focusable=True, wrap_lines=False)
    area.window.always_hide_cursor = to_filter(True)  # scrolls with the keys, no visible caret
    kb = KeyBindings()

    @kb.add("escape", eager=True)
    @kb.add("enter")
    @kb.add("q")
    @kb.add("left")
    @kb.add("backspace")
    def _(e):
        e.app.exit()

    @kb.add("c-c")
    def _(e):
        e.app.exit(exception=Quit())

    root = HSplit([area, Window(FormattedTextControl([("class:dim", f" {hint}")]), height=1)])
    app = Application(layout=Layout(root, focused_element=area), key_bindings=kb, style=STYLE,
                      full_screen=True, **IO)
    app.ttimeoutlen = 0.05
    app.run()


# ── project spec ─────────────────────────────────────────────────────
class Project:
    def __init__(self, path):
        self.path = os.path.abspath(path) if path else None
        self.spec = spec_mod.load(self.path) if self.path else None

    @property
    def name(self) -> str:
        if not self.spec:
            return "no spec yet"
        title = self.spec.get("info", {}).get("title", "API")
        return f"{title} · {os.path.relpath(self.path)}"

    def reload(self):
        if self.path:
            self.spec = spec_mod.load(self.path)

    def ensure(self):
        """Create a spec file when the project has none (asked once)."""
        if self.spec:
            return
        notice(" No OpenAPI file in this folder yet; let's create one.")
        folder = os.path.basename(os.getcwd()) or "API"
        filename = os.path.relpath(self.path) if self.path else text(
            "Spec file", "openapi.yaml",
            check=lambda v: None if v.endswith((".yaml", ".yml", ".json"))
            else "Use .yaml, .yml or .json")
        title = text("API title", folder.replace("-", " ").replace("_", " ").title())
        server = text("Server URL", "http://localhost:3000", allow_empty=True,
                      help_text="(empty for none)")
        if os.path.exists(filename) and not self.path:
            raise ApidogError(f"{filename} already exists; run cli-apispec -p {filename}")
        self.spec = spec_mod.new_spec(title, server=server or None)
        self.path = os.path.abspath(filename)
        spec_mod.save(self.spec, self.path)
        notice(f" Created {filename}", "ok")


def pick_spec(root: str):
    found = browse.discover_specs(root)
    if len(found) <= 1:
        return found[0] if found else None
    labels = [os.path.relpath(f, root) for f in found]
    return found[select("Several OpenAPI files found; which one?", labels,
                        hint="↑↓ move · Enter select · q quit")]


# ── list flow ────────────────────────────────────────────────────────
def list_flow(project: Project):
    if not project.spec or not list(iter_operations(project.spec)):
        notice(" No endpoints yet. Choose Create API first.", "warn")
        return
    ep_index = 0
    while True:
        rows = browse.endpoint_rows(project.spec)
        try:
            ep_index = select(f"{project.name} · {len(rows)} endpoint(s)",
                              [r["label"] for r in rows], index=ep_index)
        except Back:
            return
        row = rows[ep_index]
        resp_index = 0
        while True:
            resps = browse.response_rows(project.spec, row["method"], row["path"])
            if not resps:
                notice(" This endpoint has no responses.", "warn")
                break
            try:
                resp_index = select(f"{row['method']} {row['path']}",
                                    [r["label"] for r in resps], subtitle=row["summary"],
                                    index=resp_index)
            except Back:
                break
            d = browse.detail(project.spec, row["method"], row["path"], resps[resp_index]["code"])
            pager(browse.render_detail(d))


# ── create flow ──────────────────────────────────────────────────────
PARAM_TYPES = ["string", "integer", "number", "boolean", "array<string>", "array<integer>"]
FIELD_TYPES = ["string", "integer", "number", "boolean", "object", "array<string>",
               "array<integer>"]
CONTENT_TYPES = ["application/json", "multipart/form-data", "application/x-www-form-urlencoded"]
COMMON_CODES = ["200", "201", "204", "400", "401", "403", "404", "409", "422", "500"]


def _schema_names(work: dict, draft: dict) -> list:
    return list(work.get("components", {}).get("schemas", {})) + list(draft["new_schemas"])


def _new_schema(work: dict, draft: dict) -> str:
    taken = set(_schema_names(work, draft))
    name = text("Schema name", help_text="e.g. Product",
                check=lambda v: "Use letters, digits and _ only, starting with a letter"
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", v)
                else (f"{v} already exists" if v in taken else None))
    fields = []
    while True:
        try:
            fname = text(f"{name} field #{len(fields) + 1} name", allow_empty=bool(fields),
                         help_text="(empty to finish)" if fields else "",
                         check=lambda v: None if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", v)
                         else "Letters, digits, _ and - only")
        except Back:
            if not fields:
                raise
            break
        if not fname:
            break
        refs = [f"${n}" for n in _schema_names(work, draft)] + \
               [f"array<${n}>" for n in _schema_names(work, draft)]
        try:
            ftype = (FIELD_TYPES + refs)[select(f"{name}.{fname} type", FIELD_TYPES + refs)]
            required = confirm(f"Is {name}.{fname} required?", default=True)
        except Back:
            continue
        fields.append({"name": fname, "type": ftype, "required": required})
    draft["new_schemas"][name] = fields
    return name


def _pick_body(work: dict, draft: dict, title: str, allow_none: bool = True,
               default_array: bool = False):
    """-> (schema name or None, is_array). New schemas are added to the draft."""
    names = _schema_names(work, draft)
    options = (["(no body)"] if allow_none else []) + names + ["+ New schema"]
    choice = options[select(title, options)]
    if choice == "(no body)":
        return None, False
    name = _new_schema(work, draft) if choice == "+ New schema" else choice
    is_array = confirm(f"Is it a list of {name} (array)?", default=default_array)
    return name, is_array


def _describe_draft(draft: dict) -> str:
    bits = [f"{draft.get('method', '?')} {draft.get('path', '?')}"]
    for p in draft["params"]:
        bits.append(f"{p['in']}:{p['name']}")
    if draft.get("body"):
        bits.append("body:" + browse.body_text(draft["body"]["schema"], draft["body"]["array"]))
    for r in draft["responses"]:
        bits.append(r["code"])
    return " · ".join(bits)


def _step_name(work, draft):
    draft["name"] = text("API name", draft.get("name", ""), help_text="e.g. Get products")


def _step_method(work, draft):
    methods = browse.WIZARD_METHODS
    current = methods.index(draft["method"]) if draft.get("method") in methods else 0
    draft["method"] = methods[select(f"Method for \"{draft['name']}\"", methods, index=current)]


def _step_path(work, draft):
    default = draft.get("path") or browse.suggest_path(draft["name"])
    draft["path"] = text(f"{draft['method']} path", default, help_text="use {id} for path params",
                         check=lambda v: browse.validate_path(v, draft["method"], work))


def _step_tag(work, draft):
    tags = sorted({t for _, _, op in iter_operations(work) for t in op.get("tags", [])})
    options = ["(no tag)"] + tags + ["+ New tag"]
    current = options.index(draft["tag"]) if draft.get("tag") in options else 0
    choice = options[select("Tag (folder)", options, index=current)]
    if choice == "+ New tag":
        guess = draft["path"].strip("/").split("/")[0].replace("-", " ").title()
        choice = text("New tag", guess)
    draft["tag"] = "" if choice == "(no tag)" else choice


def _step_path_params(work, draft):
    names = re.findall(r"\{([^}]+)\}", draft["path"])
    draft["params"] = [p for p in draft["params"] if p["in"] != "path" or p["name"] in names]
    for name in names:
        existing = next((p for p in draft["params"] if p["in"] == "path" and p["name"] == name), None)
        current = PARAM_TYPES.index(existing["type"]) if existing else (1 if name.endswith("id") else 0)
        ptype = PARAM_TYPES[select(f"Type of path param {{{name}}}", PARAM_TYPES[:4], index=current)]
        if existing:
            existing["type"] = ptype
        else:
            draft["params"].append({"name": name, "in": "path", "type": ptype, "required": True})


def _add_param(work, draft, loc: str):
    taken = {p["name"] for p in draft["params"] if p["in"] == loc}
    name = text(f"{loc.title()} name", help_text="e.g. page" if loc == "query" else "e.g. X-Tenant-Id",
                check=lambda v: f"{v} already added" if v in taken else
                (None if re.fullmatch(r"[A-Za-z0-9_.\-\[\]]+", v) else "No spaces or ':'"))
    ptype = PARAM_TYPES[select(f"Type of {name}", PARAM_TYPES)]
    required = confirm(f"Is {name} required?", default=loc == "header")
    desc = text(f"Description of {name}", allow_empty=True, help_text="(optional)")
    draft["params"].append({"name": name, "in": loc, "type": ptype, "required": required,
                            "description": desc})


def _step_request(work, draft):
    while True:
        options = ["Continue to responses", "+ Query param", "+ Header"]
        options.append("Change request body" if draft.get("body") else "+ Request body")
        removable = [p for p in draft["params"] if p["in"] != "path"]
        if removable or draft.get("body"):
            options.append("- Remove something")
        choice = options[select(f"Request of {draft['method']} {draft['path']}", options,
                                subtitle=_describe_draft(draft))]
        try:
            if choice == "Continue to responses":
                return
            if choice == "+ Query param":
                _add_param(work, draft, "query")
            elif choice == "+ Header":
                _add_param(work, draft, "header")
            elif choice in ("+ Request body", "Change request body"):
                name, is_array = _pick_body(work, draft, "Request body schema")
                if name is None:
                    draft["body"] = None
                    continue
                ctype = CONTENT_TYPES[select("Body content type", CONTENT_TYPES)]
                draft["body"] = {"schema": name, "array": is_array, "content_type": ctype}
            elif choice == "- Remove something":
                labels = [f"{p['in']} {p['name']}" for p in removable] + \
                         (["request body"] if draft.get("body") else [])
                i = select("Remove which?", labels)
                if i < len(removable):
                    draft["params"].remove(removable[i])
                else:
                    draft["body"] = None
        except Back:
            continue  # cancel this sub-step, stay on the request menu


def _add_response(work, draft):
    used = {r["code"] for r in draft["responses"]}
    codes = [c for c in COMMON_CODES if c not in used]
    labels = [f"{c} - {browse.STATUS_TEXT.get(c, '')}" for c in codes] + ["Other code..."]
    if not draft["responses"]:
        first = "201" if draft["method"] == "POST" else "204" if draft["method"] == "DELETE" else "200"
        index = codes.index(first) if first in codes else 0
    else:
        index = codes.index("404") if "404" in codes else 0
    i = select("Response status", labels, index=index)
    if i == len(codes):
        code = text("Status code", check=lambda v: None if re.fullmatch(r"[1-5][0-9X]{2}|default", v)
                    and v not in used else "3-digit code not used yet, e.g. 418")
    else:
        code = codes[i]
    desc = text(f"Description of {code}", browse.default_description(code, draft["name"]))
    schema, is_array = (None, False)
    if code != "204":
        schema, is_array = _pick_body(work, draft, f"Body of {code}",
                                      default_array=draft["method"] == "GET"
                                      and "{" not in draft["path"] and code.startswith("2"))
    draft["responses"].append({"code": code, "description": desc, "schema": schema,
                               "array": is_array})


def _step_responses(work, draft):
    if not draft["responses"]:
        try:
            _add_response(work, draft)
        except Back:
            raise  # back to the request step
    while True:
        options = ["Review & save", "+ Add response"] + (["- Remove a response"]
                                                          if len(draft["responses"]) > 1 else [])
        labels = [f"{r['code']} - {r['description']}" for r in draft["responses"]]
        choice = options[select(f"Responses of {draft['method']} {draft['path']}", options,
                                subtitle=" · ".join(labels))]
        try:
            if choice == "Review & save":
                return
            if choice == "+ Add response":
                _add_response(work, draft)
            else:
                i = select("Remove which response?", labels)
                draft["responses"].pop(i)
        except Back:
            continue


def _step_review(work, draft):
    preview = copy.deepcopy(work)
    draft["operation_id"] = browse.suggest_operation_id(work, draft["name"])
    browse.apply_draft(preview, draft)
    first = draft["responses"][0]["code"] if draft["responses"] else None
    text_ = browse.render_detail(browse.detail(preview, draft["method"], draft["path"], first))
    extra = [f"  {r['code']} - {r['description']}" for r in draft["responses"]]
    if draft["new_schemas"]:
        extra += ["", "NEW SCHEMAS"] + [f"  {n}: " + ", ".join(
            f"{f['name']}:{f['type']}{'*' if f['required'] else ''}" for f in fields)
            for n, fields in draft["new_schemas"].items()]
    pager(text_ + "\n\nALL RESPONSES\n" + "\n".join(extra),
          hint="Preview · ↑↓ scroll · Esc/Enter continue")
    choice = select(f"Save {draft['method']} {draft['path']}?",
                    ["Save", "Discard"], hint="↑↓ move · Enter select · Esc back")
    draft["save"] = choice == 0


STEPS = [_step_name, _step_method, _step_path, _step_tag, _step_path_params,
         _step_request, _step_responses, _step_review]


def create_flow(project: Project):
    project.ensure()
    work = copy.deepcopy(project.spec)
    draft = {"params": [], "body": None, "responses": [], "new_schemas": {}}
    step = 0
    while step < len(STEPS):
        try:
            STEPS[step](work, draft)
            step += 1
        except Back:
            if step == 0:
                return
            step -= 1
            if STEPS[step] is _step_path_params and not re.search(r"\{", draft.get("path", "")):
                step -= 1  # nothing to ask there; skip it going back too
    if not draft.get("save"):
        notice(" Discarded.", "warn")
        return
    browse.apply_draft(work, draft)
    spec_mod.save(work, project.path)
    project.spec = work
    result = validate(work)
    notice(f" Saved {draft['method']} {draft['path']} to {os.path.relpath(project.path)}", "ok")
    for e in result["errors"]:
        notice(f"   error: {e}", "err")


# ── entry point ──────────────────────────────────────────────────────
def open_docs(project: Project, state: dict):
    """Start the docs + mock server once (background thread) and open the browser."""
    import webbrowser
    from .core import docs
    if not project.spec:
        raise ApidogError("No spec yet; create an API first")
    if "url" not in state:
        path = project.path
        server = docs.make_server(project.spec, "127.0.0.1", 0,
                                  spec_loader=lambda: spec_mod.load(path))
        port = server.server_address[1]
        docs.serve_in_thread(server)
        state["url"] = f"http://127.0.0.1:{port}/"
    opened = webbrowser.open(state["url"])
    notice(f" Docs on {state['url']}  (mock at {state['url']}mock, stops when you quit)"
           + ("" if opened else " - open it in your browser"), "ok")


def run_menu(project: Project):
    index, docs_state = 0, {}
    while True:
        count = len(list(iter_operations(project.spec))) if project.spec else 0
        options = ["Create API", f"List API ({count})", "Open docs in browser", "Quit"]
        try:
            index = select(f"cli-apispec · {project.name}", options, index=index,
                           hint="↑↓ move · Enter select · q quit")
        except Back:
            return
        if index == 3:
            return
        try:
            if index == 2:
                open_docs(project, docs_state)
            else:
                (create_flow if index == 0 else list_flow)(project)
        except ApidogError as e:
            notice(f" {e}", "err")
        project.reload()


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("-p", "--project", "path", type=click.Path(), help="OpenAPI file to use")
@click.option("--list", "plain", is_flag=True, help="Print endpoints and responses, no TUI")
@click.option("--detail", nargs=3, metavar="METHOD PATH CODE",
              help="Print the detail page of one response, no TUI")
def main(path, plain, detail):
    """Browse and create the APIs of the project in the current folder."""
    try:
        interactive = sys.stdin.isatty() and sys.stdout.isatty() and not plain and not detail
        if path is None:
            found = browse.discover_specs(os.getcwd())
            if interactive:
                path = pick_spec(os.getcwd())
            elif found:
                path = found[0]
        elif not os.path.exists(path) and not interactive:
            raise ApidogError(f"File not found: {path}")
        if not interactive:
            if not path:
                raise ApidogError("No OpenAPI 3 file found here (looked for openapi.yaml, "
                                  "swagger.json, api.json, ...). Use -p FILE.")
            spec = spec_mod.load(path)
            if detail:
                click.echo(browse.render_detail(browse.detail(spec, *detail)))
            else:
                click.echo(browse.render_list(spec))
            return
        project = Project(path if path and os.path.exists(path) else None)
        if path and not project.path:
            project.path = os.path.abspath(path)  # created on first Create
        run_menu(project)
    except (Quit, Back):
        pass
    except ApidogError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
