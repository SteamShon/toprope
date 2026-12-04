"""A base representation read by `toprope-shell` (ADR-0068 §3): what it refines, what stops the
shell, and what it reports as not used yet."""
import copy
from pathlib import Path

import pytest
import yaml
from starlette.testclient import TestClient

from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.shell import build_app
from toprope.shell.cli import build_parser, open_representation
from toprope.shell.representation import RepresentationError, find_representation, load_representation
from toprope.store import MemoryEventStore

HERE = Path(__file__).resolve().parents[1] / "examples" / "recall"
D = load_domain(HERE / "recall.domain.yaml")
BODY = yaml.safe_load((HERE / "recall.representation.yaml").read_text())
PEOPLE = {"tok-ana": Caller(Actor("ana", "person", ("quality",)))}


def client(body=BODY) -> TestClient:
    ex = Execution(D, MemoryEventStore(), StaticIdentity(PEOPLE))
    ex.seed_world()
    c = TestClient(build_app(ex, representation=load_representation(D, body)), base_url="http://127.0.0.1:8766")
    c.post("/login", data={"token": "tok-ana"})
    return c


def edited(**views) -> dict:
    body = copy.deepcopy(BODY)
    for path, value in views.items():
        node = body
        *head, last = path.split("__")
        for k in head:
            node = node.setdefault(k, {})
        node[last] = value
    return body


def test_the_example_representation_is_found_next_to_the_declaration():
    assert find_representation(D, HERE) == HERE / "recall.representation.yaml"


def test_a_list_takes_the_columns_and_sort_it_names():
    page = client().get("/o/Recall").text
    head = page.split("<thead>")[1].split("</thead>")[0]
    assert head == "<tr><th>id</th><th>state</th><th>lot</th></tr>" and "<th>reason</th>" not in page
    rows = page.split("<tbody>")[1]
    assert rows.index("L-7") < rows.index("L-8") < rows.index("L-9")
    desc = client(edited(views__Recall__list={"columns": ["lot"], "sort": "-lot"})).get("/o/Recall").text
    body = desc.split("<tbody>")[1]
    assert body.index("L-9") < body.index("L-8") < body.index("L-7")


def test_a_list_is_grouped_by_the_field_it_names():
    page = client().get("/o/Store").text
    assert "<h2>state: stocked</h2>" in page and "<h2>state: pulled</h2>" in page
    pulled = page.split("<h2>state: pulled</h2>")[1].split("</table>")[0]
    assert "S-4" in pulled and "S-1" not in pulled


def test_a_detail_has_the_sections_it_names_and_keeps_the_other_fields():
    page = client(edited(views__Recall__detail={"sections": [{"title": "What", "fields": ["lot"]}]})).get("/o/Recall/R-2").text
    assert "<h2>What</h2>" in page and "<h2>Other fields</h2>" in page
    assert page.index("<th>lot</th>") < page.index("<h2>Other fields</h2>") < page.index("<th>reason</th>")


def test_a_detail_shows_only_the_actions_it_names_in_that_order():
    body = edited(views__Recall__detail={"actions": ["close_recall"]})
    page = client(body).get("/o/Recall/R-1").text
    assert "<th>close_recall</th>" in page and "<th>start_recall</th>" not in page


def test_a_form_orders_its_fields_and_asks_to_confirm():
    form = client().get("/o/Recall/R-1/do/start_recall").text
    assert "type=checkbox name=_confirm required" in form and "Every store that stocked the lot" in form


def test_a_name_the_interface_does_not_have_stops_the_shell():
    for body, says in ((edited(views__Recall__list={"columns": ["colour"]}), "Recall does not have"),
                       (edited(views__Ghost={"list": {}}), "no object type Ghost"),
                       (edited(views__Recall__detail={"actions": ["pull_lot"]}), "does not act on a Recall"),
                       (edited(forms__start_recall={"fields": ["why"]}), "not a param of start_recall"),
                       (edited(forms__shout={}), "no action shout"),
                       (edited(targets={"domain": "shop", "interface": "1.x"}), "targets the domain 'shop'"),
                       (edited(views__Recall__list={"width": 3}), "Additional properties")):
        with pytest.raises(RepresentationError, match=says):
            load_representation(D, body)


def test_a_host_overlay_is_not_read_in_the_first_slice():
    with pytest.raises(RepresentationError, match="host overlay"):
        load_representation(D, {"overlay": "acme", "extends": {"representation": "recall-ui", "version": "1.x"},
                                "targets": {"domain": "recall", "interface": "1.x"}})


def test_what_is_not_used_yet_is_reported_on_start_and_on_the_home_page(capsys):
    body = edited(views__Store__board={"by": "state"}, aliases={"lot": "batch"})
    rep = load_representation(D, body)
    assert any("board" in x for x in rep.not_used) and any("aliases" in x for x in rep.not_used)
    assert "Parts of the representation not used yet" in client(body).get("/").text


def test_the_command_line_finds_reports_and_refuses(tmp_path, capsys):
    args = build_parser().parse_args(["--domain", str(HERE / "recall.domain.yaml"), "--identity", "git"])
    assert open_representation(D, args).name == "recall-ui"
    assert "views and forms from" in capsys.readouterr().err
    off = build_parser().parse_args(["--domain", str(HERE / "recall.domain.yaml"), "--identity", "git", "--no-representation"])
    assert open_representation(D, off) is None
    broken = tmp_path / "x.representation.yaml"
    broken.write_text(yaml.safe_dump(edited(views__Recall__list={"columns": ["colour"]})))
    bad = build_parser().parse_args(["--domain", "d.yaml", "--identity", "git", "--representation", str(broken)])
    with pytest.raises(SystemExit, match="error --representation: .*colour"):
        open_representation(D, bad)
