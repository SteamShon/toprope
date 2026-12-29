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
    account = 'LinkOne(obj, Ids_Account, Get(o, "account"))'
    listed = f'Attr({account}, "campaigns")'
    assert ex("target.account.name") == f'Attr({account}, "name")'
    assert ex("count(target.account.campaigns)") == f"OpCount(LinkMany(obj, Ids_Campaign, {listed}))"
    assert f"OpAll(LinkWhole(obj, Ids_Campaign, {listed}), " in ex("all(target.account.campaigns, c, c.budget > 0)")
    assert ex("count(referrers('account', target.account))") == f'OpCount(RefsOf(obj, Seq_Campaign, "account", {account}))'
    # From an item a quantifier binds: its own links are followed too, not read as ids.
    assert 'Attr(LinkOne(obj, Ids_Account, Attr(q_c_0, "account")), "name")' in ex("any(target.account.campaigns, c, c.account.name == 'Main')")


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


# Declarations the review of this change found (2026-12-29): TLC said "checked", and the interpreter breaks each.
REVIEW = Path(__file__).resolve().parent / "tla" / "review"


def found(name):
    d = load_domain(REVIEW / f"{name}.domain.yaml")
    assert not [i for i in validate_domain(d) if i.severity != "warning"]
    return d, export(d)


def line(e, start):
    return next(x for x in e.module.splitlines() if x.startswith(start))


def test_the_links_of_an_item_of_unknown_type_are_not_guessed():
    d, e = found("listlit-ok")                       # any([target.parent], x, x.account.cap == 5)
    assert "a link of a bound item" in e.left_out["set_budget"] and list(partial(d, e)) == ["small"]


def test_a_left_out_move_that_a_modeled_guard_reads_makes_the_check_partial():
    d, e = found("leftguard")                        # `raise_cap` is left out, and `set_budget` asks for the cap
    assert set(e.left_out) == {"raise_cap"} and partial(d, e) == {"small": ["raise_cap"]}


def test_a_reservations_key_that_can_change_under_its_claim_is_not_modeled():
    import pytest
    from toprope.tla import Unsupported
    with pytest.raises(Unsupported, match="the key of the reservation"):
        export(load_domain(REVIEW / "reskey.domain.yaml"))


def test_a_null_key_holds_nothing_and_a_new_object_needs_a_free_one():
    _, e = found("resnull1")
    assert 'Tag(k) = "s" /\\ k # S("")' in line(e, "Holders_")
    _, e = found("rescreate")
    made = e.module[e.module.index("\nCreate_"):]
    assert "Cardinality(Holders_" in made[:made.index("obj' =")]


def test_params_that_an_operation_or_a_rule_reads_keep_their_values():
    _, e = found("foreach")                          # only `for_each: target.campaigns` reads the list `relink` sets
    assert 'S("C-1")' in line(e, "Step_relink") and 'S("C-2")' in line(e, "Step_relink")
    _, e = found("njrule")                           # only a rule reads `tier`
    assert 'S("gold")' in line(e, "Create_make")


def test_a_ref_can_name_an_object_the_model_made_once_it_is_made():
    _, e = found("fresh")
    assert 'S("new-Account")' in line(e, "Step_move") and '(p_to # S("new-Account") \\/ "new-Account" \\in DOMAIN obj)' in e.module


def test_a_fan_outs_list_is_followed_along_its_links():
    d, e = found("opdrive")                          # `for_each: target.lead.campaigns`; `relink`, left out, sets that list
    assert partial(d, e) == {"vip-live": ["relink"]}


def test_a_reservation_is_asked_with_the_key_the_step_leaves():
    for name in ("keyset-unsound", "keyset-false"):  # `take` sets the key and claims it in one step
        step = found(name)[1].module.split("\nDo_take_clerk")[1].split("\nStep_")[0]
        assert "Key_one_per_book(n)" in step and "[obj EXCEPT ![i] = " in step


def test_a_param_that_sets_the_stage_keeps_its_values():
    _, e = found("statefield2")                      # no expression names the stage; the matrix reads it
    assert 'S("held")' in line(e, "Step_force")


def test_a_key_that_names_an_object_not_there_holds_nothing():
    _, e = found("dangle")
    assert "\\cap DOMAIN obj THEN Get(o, \"book\") ELSE N" in line(e, "Key_")


def test_a_list_written_out_adds_each_of_its_items():
    _, e = found("dupsum")                           # sum([target.a, target.b], …), and both name one object
    assert "OpSumEach(" in line(e, "Holds_")


def test_an_optional_param_is_tried_left_out_and_given():
    _, e = found("optional")
    assert "p_force \\in {N, B(TRUE), B(FALSE)}" in line(e, "Step_raise_budget")
    r = load_yaml((REVIEW / "optional.domain.yaml").read_text())
    r["actions"]["raise_budget"]["params"]["note"] = {"type": "string", "optional": True}      # nothing reads it
    assert "p_note \\in {N}" in line(export(Domain.model_validate(r)), "Step_raise_budget")


def test_an_operation_hands_an_optional_param_on_and_the_gate_refuses_a_missing_one():
    _, e = found("optional-in-a-step")
    assert e.left_out == {} and "p_to \\in {N, I(0)" in line(e, "Start_plan")
    assert '= "i") /\\ Do_set_budget_system(t[2], ' in e.module and '(Tag(runs["plan"].params["to"]) = "i")' in e.module


def test_a_rule_that_reads_a_param_keeps_its_values():
    """`params.to` is only copied into a field nothing reads, and an outcome rule reads the param itself."""
    r = load_yaml((REVIEW / "statefield2.domain.yaml").read_text())
    r["objects"]["Loan"]["properties"]["note"] = {"type": "string"}
    r["actions"]["spoil"]["params"] = {"why": {"type": "string"}}
    r["actions"]["spoil"].setdefault("effects", []).append({"set": {"target.note": "params.why"}})
    r["rules"] = {"why": {"on": "Loan.held", "requires": {"check": "params.why == 'example'"}, "reason": "Say why."}}
    assert 'S("example")' in line(export(Domain.model_validate(r)), "Step_spoil")


def test_two_states_differ_by_more_than_the_move_that_led_there():
    _, e = found("optional-in-a-step")
    assert "View == <<obj, runs>>" in e.module and "VIEW View" in e.cfg


def test_an_operation_with_a_string_param_replays(tmp_path):
    """The explorer starts an operation with one value of a string. A trace with another was `model mismatch`."""
    from toprope.tla.replay import Step, replay_joint
    r = load_yaml((REVIEW / "optional-in-a-step.domain.yaml").read_text())
    r["objects"]["Campaign"]["properties"]["budget"] = {"type": "string"}
    for p in (r["actions"]["set_budget"]["params"], r["operations"]["plan"]["params"]):
        p["to"]["type"] = "string"
    r["invariants"][0]["check"] = "not exists(target.budget) or target.budget != ''"
    d = Domain.model_validate(r)
    start = {"campaign": "C-1", "to": ""}
    out = replay_joint(d, d.invariants[0], [Step("plan", "buyer", "-", start, "start", "plan"),
                                            Step("set_budget", "system", "C-1", {}, "step", "plan", "written")])
    assert out["reproduced"], out


def test_a_new_object_claims_by_the_stage_it_is_left_in():
    _, e = found("create-stage")                     # it starts `out`, and an effect sets it `idle`: no claim
    made = e.module[e.module.index("\nCreate_"):]
    assert 'Get(n, "status") \\notin {S("out")} \\/ Cardinality(' in made[:made.index("obj' =")]


def test_a_list_param_is_tried_with_one_with_all_and_with_none():
    _, e = found("manylist")
    head = line(e, "Step_keep")
    assert 'L(<<S("C-1"), S("C-2")>>)' in head and "L(<<>>)" in head


def test_a_step_gives_a_param_only_a_value_of_its_enum():
    _, e = found("optenum")
    assert '\\in {S("calm"), S("loud")}' in e.module[e.module.index("\nOpStep_"):]


def test_a_command_acts_only_on_an_object_of_its_type():
    _, e = found("optional-in-a-step")
    assert line(e, "Do_set_budget_system(").endswith("== i \\in Ids_Campaign \\cap DOMAIN obj /\\ \\E mv \\in {<<\"-\", \"-\">>} :")


def test_a_run_that_does_not_end_is_not_checked(tmp_path, monkeypatch):
    """TLC's bound counts states, and an action with four optional params has a few states and millions of moves."""
    import subprocess
    from toprope.tla.tlc import PASSING, model_check
    d = load_domain(REVIEW / "patch4.domain.yaml")

    def hangs(cmd, timeout=None, **kw):
        assert timeout is not None, "TLC runs with no time limit"
        raise subprocess.TimeoutExpired(cmd, timeout)
    monkeypatch.setattr(subprocess, "run", hangs)
    r = model_check(d, Path("no.jar"), tmp_path, "t")
    assert r["verdict"].startswith("not checked: TLC did not finish in 600 seconds. Fix:") and r["judged"] not in PASSING


def test_a_step_with_no_target_replays():
    from toprope.tla.replay import Step, _same
    move = {"operation": "plan", "step": 1, "action": "set_budget", "target": None, "outcome": "denied"}
    assert _same(move, Step("set_budget", "system", "?", {}, "step", "plan", "refused"))
