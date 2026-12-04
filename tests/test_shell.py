"""`toprope-shell` (ADR-0068): sign-in on a developer's machine and on a shared host, the session
cookie and form token, and the overview and lists generated from the declaration."""
import time
from pathlib import Path

import jwt
import pytest
from starlette.testclient import TestClient

from toprope.decl import Domain, load_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.identity.jwt import JWTIdentity
from toprope.semantics.types import Actor, Grant
from toprope.shell import COOKIE, build_app
from toprope.shell.cli import check_host
from toprope.store import MemoryEventStore

RECALL = Path(__file__).resolve().parents[1] / "examples" / "recall" / "recall.domain.yaml"
PEOPLE = {"tok-ana": Caller(Actor("ana", "person", ("quality",))),
          "tok-lee": Caller(Actor("lee", "person", ("legal",))),
          "tok-bot": Caller(Actor("bot", "agent", ("quality",)), Actor("ana", "person", ("quality",)),
                            Grant("g", frozenset({"start_recall"})))}
KEY, AUD = "test-key-for-the-shell-0123456789abcdef", "toprope-shell"


def shell(domain=None, identity=None, **kw) -> TestClient:
    ex = Execution(domain or load_domain(RECALL), MemoryEventStore(), identity or StaticIdentity(PEOPLE))
    ex.seed_world()
    return TestClient(build_app(ex, **kw), base_url="http://127.0.0.1:8766")


def signed_in(token="tok-ana", **kw) -> TestClient:
    c = shell(**kw)
    r = c.post("/login", data={"token": token}, follow_redirects=False)
    assert r.status_code == 303 and COOKIE in r.cookies
    return c


def test_nothing_is_shown_before_sign_in():
    c = shell()
    for path in ("/", "/o/Recall"):
        r = c.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


def test_a_person_signs_in_once_into_a_strict_http_only_session():
    c = shell()
    r = c.post("/login", data={"token": "tok-ana"}, follow_redirects=False)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    page = c.get("/").text
    assert "ana (quality)" in page and "Recall" in page and "Store" in page


def test_an_unknown_token_or_an_agent_does_not_sign_in():
    c = shell()
    for token in ("nope", "tok-bot"):          # agents use MCP, not the shell
        r = c.post("/login", data={"token": token}, follow_redirects=False)
        assert r.status_code == 200 and COOKIE not in r.cookies and "does not sign in" in r.text


def test_a_sign_in_posted_from_another_site_is_refused():
    r = shell().post("/login", data={"token": "tok-ana"}, headers={"origin": "https://evil.example"},
                     follow_redirects=False)
    assert r.status_code == 403


def test_the_overview_counts_each_object_type_by_state():
    page = signed_in().get("/").text
    assert "started: 2" in page and "draft: 1" in page          # R-2, R-3 started; R-1 draft
    assert "pulled: 1" in page and "stocked: 3" in page


def test_a_list_shows_the_declared_fields_and_filters_by_state():
    c = signed_in()
    page = c.get("/o/Recall").text
    assert "<th>lot</th>" in page and "R-1" in page and "L-7" in page and "R-2" in page
    started = c.get("/o/Recall?state=started").text
    assert "R-2" in started and "R-3" in started and "R-1" not in started
    assert "S-1" in c.get("/o/Store").text and "<th>stocked</th>" in c.get("/o/Store").text


def test_what_an_object_holds_is_escaped():
    raw = load_domain(RECALL).model_dump(by_alias=True, exclude_none=True)
    raw["world"]["fixtures"][0]["Recall"]["lot"] = "<script>alert(1)</script>"
    page = signed_in(domain=Domain.model_validate(raw)).get("/o/Recall").text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page


def form_token(page: str) -> str:
    return page.split('name="form_token" value="')[1].split('"')[0]


def test_sign_out_needs_the_session_form_token():
    c = signed_in()
    assert c.post("/logout", data={"form_token": "wrong"}, follow_redirects=False).status_code == 403
    page = c.get("/", follow_redirects=False)
    assert page.status_code == 200                                  # still signed in
    r = c.post("/logout", data={"form_token": form_token(page.text)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert c.get("/", follow_redirects=False).status_code == 303     # signed out


def test_each_session_has_its_own_form_token():
    assert form_token(signed_in().get("/").text) != form_token(signed_in().get("/").text)


def test_pages_cannot_be_framed_cached_or_run_scripts():
    r = signed_in().get("/")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in r.headers["content-security-policy"]


def bearer(sub="ana", roles=("quality",), **claims) -> dict:
    tok = jwt.encode({"sub": sub, "roles": list(roles), "aud": AUD, "exp": int(time.time()) + 600, **claims},
                     KEY, algorithm="HS256")
    return {"authorization": f"Bearer {tok}"}


def test_on_a_shared_host_every_request_carries_the_companys_jwt():
    c = shell(identity=JWTIdentity(KEY, audience=AUD), bearer=True)
    assert c.get("/").status_code == 401 and c.get("/login").status_code == 401
    assert c.get("/", headers={"authorization": "Bearer forged"}).status_code == 401
    page = c.get("/", headers=bearer())
    assert page.status_code == 200 and "ana (quality)" in page.text and COOKIE not in page.cookies


def test_a_shared_host_must_sign_in_with_jwt():
    check_host("127.0.0.1", "static:tokens.yaml")
    check_host("localhost", "git")
    check_host("0.0.0.0", "jwt")
    for spec in ("static:tokens.yaml", "git"):
        with pytest.raises(SystemExit, match="use --identity jwt"):
            check_host("0.0.0.0", spec)


def test_a_list_links_each_object_and_each_link_value():
    page = signed_in().get("/o/Store").text
    assert "href='/o/Store/S-1'" in page and "href='/o/Recall/R-1'" in page


def test_the_detail_shows_fields_links_and_what_points_here():
    c = signed_in()
    store = c.get("/o/Store/S-2").text
    assert "<th>state</th><td>stocked</td>" in store and "href='/o/Recall/R-2'" in store
    recall = c.get("/o/Recall/R-2").text
    assert "Store by stocked" in recall and "href='/o/Store/S-2'" in recall and "href='/o/Store/S-3'" in recall
    assert c.get("/o/Recall/S-1").text.count("No Recall S-1") == 1       # an id of another type is not found


def test_each_action_is_allowed_or_refused_with_the_gates_reason():
    page = signed_in().get("/o/Recall/R-1").text              # ana, quality; R-1 is a draft
    start = page.split("<th>start_recall</th>")[1].split("</tr>")[0]
    close = page.split("<th>close_recall</th>")[1].split("</tr>")[0]
    assert "You may" in start
    assert "Refused (matrix)" in close and "The recall has not started." in close
    legal = signed_in("tok-lee").get("/o/Recall/R-2").text     # lee, legal: close_recall is quality's
    assert "Refused (actor)" in legal.split("<th>close_recall</th>")[1].split("</tr>")[0]
    pull = signed_in().get("/o/Store/S-1").text.split("<th>pull_lot</th>")[1].split("</tr>")[0]
    assert "Refused (actor)" in pull                           # the worker takes it, in an operation


def test_the_history_lists_who_changed_what():
    ex = Execution(load_domain(RECALL), MemoryEventStore(), StaticIdentity(PEOPLE))
    ex.seed_world()
    ex.submit("tok-ana", "start_recall", "R-1", {"reason": "contaminated"}, "k1")
    c = TestClient(build_app(ex), base_url="http://127.0.0.1:8766")
    c.post("/login", data={"token": "tok-ana"})
    page = c.get("/o/Recall/R-1").text
    assert "RecallCreated" in page and "ApprovalRecorded" in page and "approval by ana (quality)" in page


def test_a_refusal_shown_is_the_one_the_gate_gives():
    ex = Execution(load_domain(RECALL), MemoryEventStore(), StaticIdentity(PEOPLE))
    ex.seed_world()
    for token, oid in (("tok-ana", "R-1"), ("tok-lee", "R-2"), ("tok-ana", "S-1"), ("tok-ana", "R-2")):
        for name, why in ex.action_options(oid, PEOPLE[token]).items():
            if why is None or ex.d.actions[name].params:
                continue
            o = ex.submit(token, name, oid, {}, f"{token}-{oid}-{name}")
            assert (o.code, o.reason) == why, name


def action(c: TestClient, path: str, data: dict) -> str:
    page = c.get(path)
    assert page.status_code == 200, page.text
    key = page.text.split("name=_key value='")[1].split("'")[0]
    return c.post(path, data={"form_token": form_token(page.text), "_key": key, **data}).text


def test_an_allowed_action_links_to_its_form_with_one_field_per_param():
    c = signed_in()
    page = c.get("/o/Recall/R-1").text
    assert "href='/o/Recall/R-1/do/start_recall'" in page
    form = c.get("/o/Recall/R-1/do/start_recall").text
    assert "name='reason'" in form and "Needs approvals" in form and "name=_key" in form


def test_a_first_approval_is_pending_and_shown_as_open_work():
    ana = signed_in()
    first = action(ana, "/o/Recall/R-1/do/start_recall", {"reason": "contaminated"})
    assert "waiting for more approvals" in first and "legal" in first
    detail = ana.get("/o/Recall/R-1").text
    assert "Approvals in progress" in detail and "ana (quality)" in detail and "reason: contaminated" in detail
    home = ana.get("/").text
    assert "Open work" in home and "start_recall" in home


def test_the_approval_that_completes_them_applies_the_action():
    ex = Execution(load_domain(RECALL), MemoryEventStore(), StaticIdentity(PEOPLE))
    ex.seed_world()
    app = build_app(ex)
    ana, lee = TestClient(app, base_url="http://127.0.0.1:8766"), TestClient(app, base_url="http://127.0.0.1:8766")
    ana.post("/login", data={"token": "tok-ana"})
    lee.post("/login", data={"token": "tok-lee"})
    assert "waiting" in action(ana, "/o/Recall/R-1/do/start_recall", {"reason": "contaminated"})
    assert "Done." in action(lee, "/o/Recall/R-1/do/start_recall", {"reason": "contaminated"})
    assert ex.lookup("R-1")[1]["state"] == "started"
    assert "Approvals in progress" not in ana.get("/o/Recall/R-1").text      # the change reset them


def test_a_refused_action_shows_the_gates_code_and_reason():
    c = signed_in("tok-lee")                                      # legal may not close a recall
    form = c.get("/o/Recall/R-2/do/close_recall")
    assert form.status_code == 200
    key = form.text.split("name=_key value='")[1].split("'")[0]
    out = c.post("/o/Recall/R-2/do/close_recall", data={"form_token": form_token(form.text), "_key": key}).text
    assert "Refused (actor)" in out


def test_an_action_post_without_the_form_token_changes_nothing():
    ex = Execution(load_domain(RECALL), MemoryEventStore(), StaticIdentity(PEOPLE))
    ex.seed_world()
    c = TestClient(build_app(ex), base_url="http://127.0.0.1:8766")
    c.post("/login", data={"token": "tok-ana"})
    r = c.post("/o/Recall/R-1/do/start_recall", data={"form_token": "wrong", "reason": "x"})
    assert r.status_code == 403 and ex._model.approvals("R-1") == []


def test_an_action_of_another_type_is_not_found():
    page = signed_in().get("/o/Store/S-1/do/start_recall").text
    assert "No start_recall on Store S-1" in page


def test_an_operation_runs_its_fan_out_and_shows_each_step():
    ex = Execution(load_domain(RECALL), MemoryEventStore(), StaticIdentity(PEOPLE))
    ex.seed_world()
    c = TestClient(build_app(ex), base_url="http://127.0.0.1:8766")
    c.post("/login", data={"token": "tok-ana"})
    assert "href='/ops/pull_from_shelves'" in c.get("/ops").text
    form = c.get("/ops/pull_from_shelves").text
    assert "<option>R-2</option>" in form                          # a ref param lists that type's ids
    run_id = form.split("name=_run value='")[1].split("'")[0]
    page = c.post("/ops/pull_from_shelves", data={"form_token": form_token(form), "_run": run_id, "recall": "R-2"}).text
    assert "S-2" in page and "S-3" in page and "<b>done</b>" in page
    assert ex.lookup("S-2")[1]["state"] == "pulled" and ex.lookup("S-3")[1]["state"] == "pulled"
    assert run_id in c.get("/ops").text


def test_a_stopped_run_is_open_work_and_resumes_with_its_id():
    ex = Execution(load_domain(RECALL), MemoryEventStore(), StaticIdentity(PEOPLE))
    ex.seed_world()
    c = TestClient(build_app(ex), base_url="http://127.0.0.1:8766")
    c.post("/login", data={"token": "tok-ana"})
    form = c.get("/ops/pull_from_shelves").text
    run_id = form.split("name=_run value='")[1].split("'")[0]
    page = c.post("/ops/pull_from_shelves", data={"form_token": form_token(form), "_run": run_id, "recall": "R-404"}).text
    assert "stopped at step 1" in page and "Run it again" in page
    assert run_id in c.get("/").text                               # open work on the home page
    r = c.post(f"/runs/{run_id}/resume", data={"form_token": "wrong"})
    assert r.status_code == 403


def test_a_role_that_may_not_start_an_operation_is_told_so():
    assert "not your role" in signed_in("tok-lee").get("/ops").text


def test_on_a_phone_name_value_tables_stack_and_long_words_wrap():
    """Under 640px the detail's field and action tables stack into rows, other tables scroll
    sideways inside themselves, and a long refusal wraps, so the page never scrolls sideways."""
    c = signed_in()
    page = c.get("/o/Store/S-1").text
    assert page.count("<table class=kv>") >= 2          # the fields, and what you may do
    css = page.split("<style>")[1].split("</style>")[0]
    phone = css.split("@media (max-width:640px)")[1]
    assert ".kv tr" in phone and "display:block" in phone
    assert "table:not(.kv){display:block;overflow-x:auto}" in phone
    assert "overflow-wrap:anywhere" in css
