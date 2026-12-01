"""Check that a pull request's author has signed the contributor agreement (ADR-0065).

Run by .github/workflows/cla.yml on every pull request, with the signers list read from the base
branch, so a pull request cannot add its own author. Locally:

    python tools/cla_check.py --author <login> --signers .github/cla-signers.txt

The signers file has one GitHub login per line; `#` starts a comment. A login is matched without
regard to case. Until the agreement's text is published (CONTRIBUTING.md), only the maintainer is
listed, and outside pull requests are not merged.
"""
import argparse
import sys
from pathlib import Path

FIX = ("sign the contributor agreement (CONTRIBUTING.md, \"Contributor agreement\"); the maintainer "
       "then adds your login to .github/cla-signers.txt in their own pull request")


def signers(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        login = line.split("#", 1)[0].strip()
        if login:
            out.add(login.lower())
    return out


def check(author: str, signers_text: str) -> list[str]:
    """Return a list of error messages; empty means the author has signed."""
    if not author.strip():
        return [f"The pull request has no author login. Fix: run the check from the pull request event."]
    if author.strip().lower() in signers(signers_text):
        return []
    return [f"{author} has not signed the contributor agreement. Fix: {FIX}."]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--author", required=True, help="the pull request author's GitHub login")
    p.add_argument("--signers", type=Path, required=True, help="the signers file, as the base branch has it")
    a = p.parse_args(argv)
    text = a.signers.read_text() if a.signers.exists() else ""
    errors = check(a.author, text)
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    if not errors:
        print(f"{a.author} has signed the contributor agreement.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
