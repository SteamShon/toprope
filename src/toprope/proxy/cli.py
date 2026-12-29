"""`toprope-proxy`: a declaration's rules in front of an existing MCP server (ADR-0052).

    TOPROPE_TOKEN=t-sam toprope-proxy --domain shop.domain.yaml --binding binding.yaml \\
        --identity static:tokens.yaml --store sqlite:shop.db --audit audit.jsonl

An agent connects to this command (stdio) instead of the server the binding names. It is offered
the bound tools only; each gated call is checked against the declaration before it is sent, and
recorded. The proxy refuses to start when the binding and the declaration disagree.

Binding (YAML): `upstream: {command: [...]}` or `{url: ...}`; `tools: {<tool>: {action, target |
new_id, params, result} | {read: true}}`. See `toprope.proxy`. `toprope-import mcp` drafts one
from the server's tool list. A binding is served only as a person confirmed it: `--confirm-binding`
records who, when, and the hash of what is bound, and any later change needs a new confirmation
(ADR-0052 §7):

    toprope-proxy --check --domain shop.domain.yaml --binding binding.yaml        # agree? then exit

When another system holds the record (ADR-0062), `--sync` reads the objects the binding's `sync`
list tools name and records what changed around the gate; a different stage is drift, and a
gated call on that object is refused until a person decides:

    toprope-proxy --sync --domain shop.domain.yaml --binding binding.yaml --store sqlite:shop.db
    TOPROPE_TOKEN=t-dana toprope-proxy --resolve-drift O-3 --keep server --domain shop.domain.yaml \
        --binding binding.yaml --store sqlite:shop.db --identity static:tokens.yaml

    TOPROPE_TOKEN=t-dana toprope-proxy --confirm-binding --domain shop.domain.yaml \
        --binding binding.yaml --identity static:tokens.yaml

A call that got no answer, or that the proxy stopped in, is unknown, and calls on its object are
held until it is found out, whoever makes them: `--resolve` reads each one back with its tool's `read_back: {tool, done}`, and a person
decides one that cannot be read back with `--resolve-unknown <effect> --happened yes|no`.

A server that works a system's screen is bound with `upstream: {command: […], screen: true}`: what
it answers is not taken as the result, only a read-back is, and `--confirm-binding` also asks where
you checked that the system's terms allow it (`--terms`; ADR-0074).

`--tick-every SECONDS` fires due timers while serving, in the proxy's process: a timer's action
may call an upstream tool, and its reply records what was measured. A tool bound to an action only
`system` takes is called that way, and is not offered to the agent:

    TOPROPE_TOKEN=t-sam toprope-proxy --domain shop.domain.yaml --binding binding.yaml \\
        --identity static:tokens.yaml --store sqlite:shop.db --tick-every 300
"""
from __future__ import annotations

import argparse
import os
import sys

from ..errors import fixed


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="toprope-proxy", description=__doc__, allow_abbrev=False,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--domain", required=True, help="the declaration whose rules gate the calls")
    ap.add_argument("--binding", required=True, help="the binding: the upstream server and which tool is which action")
    ap.add_argument("--identity", help="static:FILE (token -> caller), jwt or git, as for toprope-server")
    ap.add_argument("--store", help="sqlite:FILE or jsonl:DIR: the gate's record, shared with a lock by "
                                    "every proxy on it")
    ap.add_argument("--audit", help="append every call, gated or read, to this JSONL file")
    ap.add_argument("--no-seed", action="store_true", help="do not load the declaration's example fixtures")
    ap.add_argument("--check", action="store_true", help="check that the binding, the server's tools and the "
                    "declaration agree, as at start, and exit")
    ap.add_argument("--confirm-binding", action="store_true", help="as a person: check the binding as at start, "
                    "then record that you confirmed it as it is (who, when, its hash)")
    ap.add_argument("--terms", metavar="NOTE", help="with --confirm-binding, for a `screen: true` server: where you "
                    "checked that the system's terms allow automated use (a link or a note); asked if left out (ADR-0074)")
    ap.add_argument("--sync", action="store_true", help="read the objects the binding's `sync` tools list, record "
                    "what changed and what drifted, print the report, and exit (ADR-0062)")
    ap.add_argument("--tick-every", type=float, metavar="SECONDS", help="while serving, fire due timers every "
                    "SECONDS, in this process, so a timer's action can call the upstream tools (ADR-0062 §4)")
    ap.add_argument("--resolve-drift", metavar="OBJECT", help="as a person: decide an object's drift, with --keep")
    ap.add_argument("--keep", choices=["gate", "server"], help="with --resolve-drift: whose stage to keep")
    ap.add_argument("--resolve", action="store_true", help="read back every call that got no answer, with its tool's "
                    "`read_back`, record whether it happened, print the report, and exit (ADR-0062)")
    ap.add_argument("--resolve-unknown", metavar="EFFECT", help="as a person: decide a call that got no answer, with "
                    "--happened")
    ap.add_argument("--happened", choices=["yes", "no"], help="with --resolve-unknown: whether the call happened")
    return ap


def _problems(binding, domain, upstream, confirmation: bool = True) -> list[str]:
    from . import check, register
    return register(binding, upstream.tools(), domain) + check(domain, binding, confirmation=confirmation)


def _caution(binding, domain) -> None:
    from . import cautions
    for c in cautions(domain, binding):
        print(f"warning: {c}", file=sys.stderr)


def _confirm(a, binding, domain) -> None:
    """A person confirms a binding as it is now: only one the proxy would start with, as themselves."""
    from pathlib import Path

    from ..adapters.cli import _confirm_on_terminal
    from ..adapters.mcp.cli import open_identity
    from . import Upstream, confirm_binding
    if not a.identity:
        raise SystemExit(fixed("--confirm-binding needs --identity", "give the identity that says who you are"))
    identity = open_identity(a.identity)
    caller = identity.resolve(os.environ.get("TOPROPE_TOKEN"))
    if caller is None:
        raise SystemExit(fixed("TOPROPE_TOKEN is missing or does not resolve to a caller",
                               "set TOPROPE_TOKEN to your token in the identity file"))
    if caller.actor.kind != "person":
        raise SystemExit(fixed(f"{caller.actor.id} is an agent; only a person confirms a binding (ADR-0041)",
                               "ask the person the agent acts for to run it"))
    if binding.unconfirmed() is None:
        print(f"{a.binding} is confirmed as it is, by {binding.confirmed['by']}")
        return
    upstream = Upstream.open(binding.upstream)
    try:
        problems = _problems(binding, domain, upstream, confirmation=False)
    finally:
        upstream.close()
    if problems:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        raise SystemExit(fixed(f"{a.binding} would not start, so it was not confirmed", "fix what is listed, then "
                               "confirm it again"))
    _caution(binding, domain)
    terms = a.terms
    if binding.screen and not terms and sys.stdin.isatty():
        terms = input("This server works a system's screen. Where did you check that its terms allow automated use? ")
    _confirm_on_terminal(identity, caller, "confirm-binding", a.binding, Path(a.binding).read_text())
    h = confirm_binding(a.binding, caller, terms=terms)
    print(f"confirmed {a.binding} as {caller.actor.id} (sha256 {h[:12]}…)")


def _record(a) -> None:
    """`--sync` and `--resolve-drift` (ADR-0062 §1): on the gate's store, under its lock."""
    import json

    from ..adapters.mcp.cli import open_identity, open_store
    from ..decl import load_domain
    from ..exec import Execution
    from . import (Binding, StillRunning, StoreLock, Upstream, UpstreamServices, guard, resolve_drift,
                   one_call, resolve_unknown, resolve_unknown_by_person, sync)
    if not a.store:
        raise SystemExit(fixed("--sync, --resolve and the person's decisions need --store",
                               "give the store the proxy serves from"))
    lock = StoreLock(a.store)
    binding, domain = Binding.load(a.binding), load_domain(a.domain)
    if a.resolve_unknown:
        if not (a.identity and a.happened):
            raise SystemExit(fixed("--resolve-unknown needs --identity and --happened",
                                   "give who you are, and `--happened yes` or `--happened no`"))
        identity = open_identity(a.identity)
        ex = Execution(domain, open_store(a.store), identity)
        with lock.gate() as ex.gate:
            ex.wait = lock.wait
            try:
                out = resolve_unknown_by_person(ex, a.resolve_unknown, a.happened == "yes",
                                                identity.resolve(os.environ.get("TOPROPE_TOKEN")))
            except (PermissionError, LookupError, StillRunning) as e:
                raise SystemExit(f"error: {e}") from None
        print(json.dumps(out))
        return
    if a.resolve_drift:
        if not (a.identity and a.keep):
            raise SystemExit(fixed("--resolve-drift needs --identity and --keep",
                                   "give who you are, and `--keep gate` or `--keep server`"))
        identity = open_identity(a.identity)
        ex = Execution(domain, open_store(a.store), identity)
        with lock.gate() as ex.gate:
            ex.wait = lock.wait
            try:
                out = resolve_drift(ex, a.resolve_drift, a.keep, identity.resolve(os.environ.get("TOPROPE_TOKEN")))
            except (PermissionError, LookupError, ValueError, StillRunning) as e:
                raise SystemExit(f"error: {e}") from None
        print(json.dumps(out))
        return
    if a.sync and not binding.sync:
        raise SystemExit(fixed(f"{a.binding} has no `sync`", "add `sync: {<Object>: {list: <read tool>, id: <field>}}`"))
    upstream = Upstream.open(binding.upstream)
    try:
        problems = _problems(binding, domain, upstream)
        if problems:
            for p in problems:
                print(f"error: {p}", file=sys.stderr)
            raise SystemExit(1)
        ex = Execution(domain, open_store(a.store), open_identity(a.identity) if a.identity else None,
                       services=UpstreamServices(upstream))
        guard(ex, binding, upstream, a.audit)      # a settled call's reply may set off another
        ex.parallel = binding.parallel and not a.sync        # a list read while a call goes on is old for its object
        try:
            with one_call(ex, lock) as one:
                up = one.services.upstream
                report = sync(one, binding, up) if a.sync else resolve_unknown(one, binding, up)
        except StillRunning as e:
            raise SystemExit(f"error: {e}") from None
    finally:
        upstream.close()
    print(json.dumps(report, indent=2, default=str))
    if report.get("drift") or report.get("still_unknown") or report.get("waiting"):
        raise SystemExit(1)


def main(argv: list[str] | None = None) -> None:
    from ..adapters.mcp.cli import open_identity, open_store
    from ..decl import load_domain
    from ..exec import Execution
    from . import (
        Binding,
        StoreLock,
        Ticker,
        Upstream,
        UpstreamServices,
        build_proxy,
    )

    a = build_parser().parse_args(argv)
    if a.sync or a.resolve_drift or a.resolve or a.resolve_unknown:
        _record(a)
        return
    if a.confirm_binding or a.check:
        binding, domain = Binding.load(a.binding), load_domain(a.domain)
        if a.confirm_binding:
            _confirm(a, binding, domain)
            return
        upstream = Upstream.open(binding.upstream)
        try:
            problems = _problems(binding, domain, upstream)
        finally:
            upstream.close()
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        if problems:
            raise SystemExit(1)
        _caution(binding, domain)
        gated = sum(1 for t in binding.tools.values() if not t.read)
        print(f"ok: {a.binding}, the server's tools and {a.domain} agree; {gated} tool(s) gated, "
              f"{len(binding.tools) - gated} read through")
        return
    if not (a.store and a.identity):
        raise SystemExit(fixed("the proxy needs --store and --identity to serve",
                               "give both, or --check to only check the binding"))
    lock = StoreLock(a.store)                      # before anything starts: a store it cannot share is refused
    binding = Binding.load(a.binding)
    domain = load_domain(a.domain)
    identity = open_identity(a.identity)
    token = os.environ.get("TOPROPE_TOKEN")
    if identity.resolve(token) is None:
        raise SystemExit(fixed("TOPROPE_TOKEN is missing or does not resolve to a caller",
                               "set TOPROPE_TOKEN to a token in the identity file"))
    upstream = Upstream.open(binding.upstream)
    problems = _problems(binding, domain, upstream)
    if problems:
        upstream.close()
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        raise SystemExit(1)
    ex = Execution(domain, open_store(a.store), identity, services=UpstreamServices(upstream))
    if not a.no_seed:
        ex.seed_world()
    ticker = None
    try:
        server = build_proxy(ex, binding, upstream, lambda: token, audit=a.audit, lock=lock)
        if a.tick_every is not None:
            try:
                ticker = Ticker(ex, a.tick_every, lock=lock, audit=a.audit).start()
            except ValueError as e:
                raise SystemExit(f"error: {e}") from None
        server.run("stdio")
    finally:
        if ticker is not None:
            ticker.stop()
        upstream.close()


__all__ = ["build_parser", "main"]
