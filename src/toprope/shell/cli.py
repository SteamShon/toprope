"""`toprope-shell`: serve one declaration over the gate as plain HTML (ADR-0068).

  toprope-shell --domain d.domain.yaml --store sqlite:events.db --identity static:tokens.yaml   # this machine
  toprope-shell --domain d.domain.yaml --store sqlite:events.db --identity git                  # as your git identity
  toprope-shell --domain d.domain.yaml --store postgres:"..." --identity jwt --host 0.0.0.0     # a shared host

A `*.representation.yaml` next to the declaration that targets its domain refines the views and
forms (ADR-0068 §3); --representation names one, and --no-representation serves the defaults.

On a shared host the company's sign-in proxy sends a JWT as a bearer token (TOPROPE_JWT_KEY,
TOPROPE_JWT_AUDIENCE, TOPROPE_JWT_ALG, TOPROPE_JWT_ISSUER, as for `toprope-server`) and does TLS.
"""
from __future__ import annotations

import argparse
import ipaddress
import sys
from pathlib import Path

from ..decl import load_domain, validate_domain
from ..errors import fixed
from ..exec import Execution


def loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def open_identity(spec: str):
    if spec == "git":
        from ..identity.git import FILE, GitIdentity
        return GitIdentity(FILE)
    from ..adapters.mcp.cli import open_identity as server_identity
    return server_identity(spec)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="toprope-shell", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--domain", required=True, help="the declaration to serve")
    ap.add_argument("--store", default="memory", help="memory, sqlite:FILE, jsonl:DIR or postgres:DSN")
    ap.add_argument("--identity", required=True, help="static:FILE, git (this machine), or jwt (a shared host)")
    ap.add_argument("--host", default="127.0.0.1", help="the address to bind; another than this machine needs --identity jwt")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--secure-cookie", action="store_true", help="mark the session cookie Secure (served over TLS)")
    ap.add_argument("--no-seed", action="store_true", help="do not load the declaration's example objects")
    rep = ap.add_mutually_exclusive_group()
    rep.add_argument("--representation", help="a base representation (default: the one next to the declaration, if any)")
    rep.add_argument("--no-representation", action="store_true", help="serve the views the declaration gives alone")
    return ap


def open_representation(domain, args):
    """The representation to serve, checked against the declaration; what it leaves unused is said."""
    from .representation import RepresentationError, find_representation, read_representation
    if args.no_representation:
        return None
    try:
        path = Path(args.representation) if args.representation else find_representation(domain, Path(args.domain).parent)
        rep = read_representation(domain, path) if path else None
    except RepresentationError as e:
        raise SystemExit(f"error --representation: {e}") from None
    if rep is not None:
        print(f"toprope-shell: views and forms from {path}", file=sys.stderr)
        for x in rep.not_used:
            print(f"  not used yet: {x}", file=sys.stderr)
    return rep


def check_host(host: str, identity: str) -> None:
    """A shared host signs people in with the company's JWT: a token file or a git email there
    would let anyone who has one act as that person from anywhere on the network."""
    if not loopback(host) and identity != "jwt":
        raise SystemExit(fixed(f"--host {host} serves the shell to other machines, with --identity {identity}",
                               "on a shared host use --identity jwt behind the company's sign-in proxy; "
                               "on your own machine leave --host at 127.0.0.1"))


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    check_host(args.host, args.identity)
    domain = load_domain(args.domain)
    errors = [i for i in validate_domain(domain) if i.severity == "error"]
    if errors:
        for i in errors:
            print(f"error {i.code} at {i.where}: {i.message}", file=sys.stderr)
        raise SystemExit(1)
    rep = open_representation(domain, args)          # a broken one stops before anything opens
    from ..adapters.mcp.cli import open_store
    ex = Execution(domain, open_store(args.store), open_identity(args.identity))
    if not args.no_seed:
        ex.seed_world()
    import uvicorn

    from . import build_app
    print(f"toprope-shell: {domain.domain} on http://{args.host}:{args.port}/", file=sys.stderr)
    uvicorn.run(build_app(ex, bearer=args.identity == "jwt", secure_cookie=args.secure_cookie, representation=rep),
                host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
