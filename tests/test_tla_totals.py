"""Limits over a total in the TLA+ export (ADR-0077 §5): a rule over two links, `referrers()` of another object, and
the objects a model makes. TLC itself runs on `tests/joint/budget-account*.domain.yaml` in the `tla` job."""
from pathlib import Path

from toprope.decl import Domain, load_domain, load_yaml, validate_domain
from toprope.tla import Expr, export
from toprope.tla.tlc import partial, reads

JOINT = Path(__file__).resolve().parent / "joint"
NAMES = ("budget-account", "budget-account.kept-list", "budget-account.made")


def raw(name="budget-account"):
    return load_yaml((JOINT / f"{name}.domain.yaml").read_text())


def test_nothing_of_a_limit_over_a_total_is_left_out():
    for name in NAMES:
        d = load_domain(JOINT / f"{name}.domain.yaml")
        assert not validate_domain(d)
        e = export(d)
        assert e.left_out == {} and partial(d, e) == {}, name
        assert e.steps


def test_the_links_of_a_path_are_followed_one_after_another():
    ex = Expr(load_domain(JOINT / "budget-account.domain.yaml"), "Campaign", "N", {}, True)
    account = 'LinkOne(obj, Get(o, "account"))'
    listed = f'Attr({account}, "campaigns")'
    assert ex("target.account.name") == f'Attr({account}, "name")'
    assert ex("count(target.account.campaigns)") == f"OpCount(LinkMany(obj, {listed}))"
    assert f"OpAll(LinkWhole(obj, {listed}, Ids_Campaign), " in ex("all(target.account.campaigns, c, c.budget > 0)")
    assert ex("count(referrers('account', target.account))") == f'OpCount(RefsOf(obj, Seq_Campaign, "account", {account}))'
    # From an item a quantifier binds: its own links are followed too, not read as ids.
    assert 'Attr(LinkOne(obj, Attr(q_c_0, "account")), "name")' in ex("any(target.account.campaigns, c, c.account.name == 'Main')")


def test_what_an_action_sets_on_a_new_object_replaces_what_it_was_made_with():
    """`:>` binds tighter than `@@`, so without the brackets the value it was made with won, and TLC checked an
    object the interpreter never makes."""
    e = export(load_domain(JOINT / "budget-account.made.domain.yaml"))
    made = next(l for l in e.module.splitlines() if "obj' = (\"new-Campaign\"" in l)
    assert '(("base" :> I(0)) @@ (' in made and made.index('"base" :> I(0)') < made.index('"base" :> N')


def test_a_param_only_a_rule_on_another_object_reads_keeps_its_values():
    """The budget of a new campaign is read by its account's limit alone. The model tried one value for it, so a
    total passed by making a campaign was "checked"."""
    e = export(load_domain(JOINT / "budget-account.made.domain.yaml"))
    head = next(l for l in e.module.splitlines() if l.startswith("Create_make_campaign_buyer =="))
    assert "I(7)" in head and "I(30)" in head and 'S("A-1"), S("A-2")' in head


def test_who_an_object_points_at_is_read_by_the_links_name():
    """A link named only as `referrers('account')` is read, so a param that sets it keeps its values."""
    r = raw()
    r["actions"]["move"] = {"description": "Move a campaign.", "actor": ["buyer"], "target": "Campaign",
                            "params": {"to": {"ref": "Account"}}, "effects": [{"set": {"target.account": "params.to"}}]}
    r["actions"].pop("raise_budget")
    e = export(Domain.model_validate(r))
    head = next(l for l in e.module.splitlines() if l.startswith("Step_move_buyer"))
    assert 'S("A-1")' in head and 'S("A-2")' in head


def test_referrers_of_an_object_with_no_id_are_none():
    """The creating action's target is not made yet. An object whose link is null does not point at it."""
    e = export(load_domain(JOINT / "budget-account.domain.yaml"))
    assert 'Refs(F, ids, l, sid) == IF Tag(sid) # "s" THEN L(<<>>)' in e.module


def test_an_invariant_reads_what_its_items_lead_to():
    d = load_domain(JOINT / "budget-account.domain.yaml")
    assert reads(d, "Account", "all(target.campaigns, c, c.account.name == 'x')") == {"Account", "Campaign"}
    r = raw()
    r["objects"]["Team"] = {"description": "A team.", "properties": {"cap": {"type": "integer"}}}
    r["links"]["team"] = {"from": "Campaign", "to": "Team", "cardinality": "many-to-one"}
    assert "Team" in reads(Domain.model_validate(r), "Account", "all(target.campaigns, c, c.team.cap > 0)")
