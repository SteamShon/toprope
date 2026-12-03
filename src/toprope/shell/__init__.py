"""`toprope-shell`: one declaration over the gate, as plain HTML (ADR-0068).

The pages are generated from the declaration: no view is written by hand, and nothing the page
does is decided here. Every action goes through Execution, so the gate decides, and its
refusals are shown as it words them.

Sign-in uses the same Identity port as `toprope-server`:
- **On a developer's machine** (the default, bound to 127.0.0.1), a person signs in with a token
  from a static file, or as the repository's git identity. The session is a cookie.
- **On a shared host** (`--host`), the company's sign-in proxy sends a JWT as a bearer token on
  every request. A static or git identity is refused there.

In both places, the session cookie is `HttpOnly` and `SameSite=Strict`, every form post carries
the session's form token, and nothing is shown before sign-in.
"""
from __future__ import annotations

import hashlib
import html
import secrets
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Route

from ..exec import Execution
from ..identity import Caller

COOKIE = "toprope_session"


def esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


@dataclass
class Session:
    credentials: str | None             # what the person signed in with (None: the git identity)
    form_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))


class Shell:
    """The pages, the sign-in and the sessions of one declaration served over Execution."""

    def __init__(self, ex: Execution, *, bearer: bool = False, secure_cookie: bool = False):
        """`bearer`: credentials come as `Authorization: Bearer` on every request (a shared host
        behind the company's sign-in proxy). Otherwise a person signs in once, into a session."""
        self.ex, self.d = ex, ex.d
        self.bearer, self.secure_cookie = bearer, secure_cookie
        self.sessions: dict[str, Session] = {}

    # -- who is asking -----------------------------------------------------------------------------
    def session(self, request: Request) -> Session | None:
        if self.bearer:
            auth = request.headers.get("authorization", "")
            if not auth.lower().startswith("bearer "):
                return None
            token = auth[7:].strip()
            key = "b:" + hashlib.sha256(token.encode()).hexdigest()
            s = self.sessions.get(key)
            if s is None or s.credentials != token:
                s = self.sessions[key] = Session(token)
            return s
        return self.sessions.get(request.cookies.get(COOKIE, ""))

    def caller(self, s: Session | None) -> Caller | None:
        if s is None:
            return None
        c = self.ex.identity.resolve(s.credentials)       # read each time: a token may be withdrawn
        return c if c is not None and c.actor.kind == "person" else None

    async def checked_form(self, request: Request, s: Session) -> dict[str, str] | None:
        """The posted form, if it carries this session's form token; None otherwise."""
        form = await request.form()
        if not secrets.compare_digest(str(form.get("form_token", "")), s.form_token):
            return None
        return {k: str(v) for k, v in form.items() if k != "form_token"}

    # -- pages -----------------------------------------------------------------------------------
    def page(self, title: str, body: str, s: Session | None, caller: Caller | None) -> HTMLResponse:
        who = ""
        if caller is not None and s is not None:
            who = (f'<span class="who">{esc(caller.actor.id)} ({esc(", ".join(caller.actor.roles))})</span>'
                   + ("" if self.bearer else
                      f'<form method="post" action="/logout" class="inline">'
                      f'<input type="hidden" name="form_token" value="{esc(s.form_token)}">'
                      f'<button>Sign out</button></form>'))
        nav = "".join(f'<a href="/o/{quote(o)}">{esc(o)}</a>' for o in self.d.objects) if caller else ""
        return HTMLResponse(
            f"<!doctype html><html lang=en><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'><title>{esc(title)} · {esc(self.d.domain)}</title>"
            f"<style>{CSS}</style></head><body><header><a href='/' class=home>{esc(self.d.domain)}</a>"
            f"<nav>{nav}</nav>{who}</header><main><h1>{esc(title)}</h1>{body}</main></body></html>",
            headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'"})

    def ids(self, obj: str) -> list[str]:
        return list(self.ex.store.streams_of(obj))

    def state_field(self, obj: str) -> str | None:
        tr = self.d.transitions.get(obj)
        return tr.field if tr else None

    def home(self) -> str:
        rows = []
        for obj, spec in self.d.objects.items():
            f = self.state_field(obj)
            counts: dict[str, int] = {}
            ids = self.ids(obj)
            for oid in ids:
                st = (self.ex.state(oid) or {}).get(f) if f else None
                counts[str(st)] = counts.get(str(st), 0) + 1
            by_state = ", ".join(f"{esc(k)}: {v}" for k, v in sorted(counts.items())) if f else ""
            rows.append(f"<tr><td><a href='/o/{quote(obj)}'>{esc(obj)}</a></td><td>{len(ids)}</td>"
                        f"<td>{by_state}</td><td>{esc(spec.description or '')}</td></tr>")
        return ("<table><thead><tr><th>Object</th><th>Count</th><th>By state</th><th>What it is</th></tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table>")

    def listing(self, obj: str, state: str | None) -> str:
        f = self.state_field(obj)
        props = [p for p in self.d.objects[obj].properties if p != f]
        links = [n for n, l in self.d.links.items() if l.from_ == obj]
        cols = ["id"] + ([f] if f else []) + props + links
        objs = [(oid, self.ex.state(oid) or {}) for oid in self.ids(obj)]
        if state and f:
            objs = [(oid, st) for oid, st in objs if str(st.get(f)) == state]
        filt = ""
        if f:
            states = sorted({str(st.get(f)) for _, st in ((o, self.ex.state(o) or {}) for o in self.ids(obj))})
            filt = ("<p class=filter>State: " + " ".join(
                f"<a href='/o/{quote(obj)}?state={quote(x)}'{' class=on' if x == state else ''}>{esc(x)}</a>" for x in states)
                + (f" <a href='/o/{quote(obj)}'>all</a>" if state else "") + "</p>")
        head = "".join(f"<th>{esc(c)}</th>" for c in cols)
        def td(oid: str, st: dict, c: str) -> str:
            if c == "id":
                return f"<td><a href='{self.href(obj, oid)}'>{esc(oid)}</a></td>"
            if c in links:
                return f"<td>{self.linked(self.d.links[c].to, st.get(c))}</td>"
            return f"<td>{esc(self.cell(st.get(c)))}</td>"
        body = "".join("<tr>" + "".join(td(oid, st, c) for c in cols) + "</tr>" for oid, st in objs)
        desc = self.d.objects[obj].description
        return ((f"<p>{esc(desc)}</p>" if desc else "") + filt +
                f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
                + ("" if objs else "<p class=empty>None.</p>"))

    @staticmethod
    def href(obj: str, oid: str) -> str:
        return f"/o/{quote(obj)}/{quote(oid, safe='')}"

    def linked(self, obj: str, v: Any) -> str:
        """A link field's value, each id a link to its object."""
        ids = v if isinstance(v, list) else ([] if v is None else [v])
        return ", ".join(f"<a href='{self.href(obj, str(i))}'>{esc(i)}</a>" for i in ids)

    def detail(self, obj: str, oid: str, caller: Caller) -> str:
        st = self.ex.state(oid) or {}
        props = self.d.objects[obj].properties
        rows = [f"<tr><th>{esc(k)}</th><td>{esc(self.cell(st.get(k)))}</td>"
                f"<td class=why>{esc(p.type or 'one of ' + ', '.join(p.enum or []))}{', optional' if p.optional else ''}</td></tr>"
                for k, p in props.items()]
        rows += [f"<tr><th>{esc(n)}</th><td>{self.linked(l.to, st.get(n))}</td><td>link to {esc(l.to)}</td></tr>"
                 for n, l in self.d.links.items() if l.from_ == obj]
        out = [f"<section><h2>Fields</h2><table><tbody>{''.join(rows)}</tbody></table></section>"]
        refs = []
        for n, l in self.d.links.items():
            if l.to != obj:
                continue
            hits = [r for r in self.ids(l.from_)
                    if (lambda v: v == oid or (isinstance(v, list) and oid in v))((self.ex.state(r) or {}).get(n))]
            if hits:
                refs.append(f"<tr><th>{esc(l.from_)} by {esc(n)}</th><td>"
                            + ", ".join(f"<a href='{self.href(l.from_, r)}'>{esc(r)}</a>" for r in hits) + "</td></tr>")
        if refs:
            out.append(f"<section><h2>Pointing here</h2><table><tbody>{''.join(refs)}</tbody></table></section>")
        out.append(self.actions_table(oid, caller))
        out.append(self.history(oid))
        return "".join(out)

    def actions_table(self, oid: str, caller: Caller) -> str:
        rows = []
        for name, why in self.ex.action_options(oid, caller).items():
            a = self.d.actions[name]
            what = ("<span class=ok>You may</span>" if why is None else
                    f"<span class=refused>Refused ({esc(why[0])})</span><div class=why>{esc(why[1])}</div>")
            rows.append(f"<tr><th>{esc(name)}</th><td>{esc(a.description)}</td><td>{what}</td></tr>")
        return ("<section><h2>What you may do</h2>"
                + (f"<table><tbody>{''.join(rows)}</tbody></table>" if rows else "<p class=empty>No action acts on it.</p>")
                + "</section>")

    def history(self, oid: str) -> str:
        rows = []
        for e in self.ex.history(oid):
            who = (e.actor or {}).get("id", "")
            if e.on_behalf_of:
                who += f" for {e.on_behalf_of.get('id', '')}"
            p = e.payload or {}
            what = (", ".join(f"{k} → {self.cell(v)}" for k, v in (p.get("changes") or {}).items() if k != "id")
                    if e.kind == "domain" else
                    f"approval by {p.get('person', '')} ({', '.join(p.get('counts') or [])})" if e.kind == "approval" else
                    "")
            rows.append(f"<tr><td>{esc(e.version)}</td><td>{esc(e.at.isoformat() if e.at else '')}</td>"
                        f"<td>{esc(e.type)}</td><td>{esc(who)}</td><td>{esc(what)}</td></tr>")
        return ("<section><h2>History</h2><table><thead><tr><th>#</th><th>When</th><th>What</th><th>Who</th>"
                f"<th>Changed</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>")

    @staticmethod
    def cell(v: Any) -> str:
        if isinstance(v, list):
            return ", ".join(str(x) for x in v)
        return "" if v is None else str(v)

    # -- routes ----------------------------------------------------------------------------------
    def app(self) -> Starlette:
        async def login_get(request: Request) -> Response:
            if self.bearer:
                return PlainTextResponse("Sign in through the company's sign-in proxy: it sends your token.", 401)
            git = self.ex.identity.resolve(None)
            alt = (f"<p>Or <button name=as_git value=1>continue as {esc(git.actor.id)}</button> (this repository's "
                   "git identity)</p>") if git is not None and git.actor.kind == "person" else ""
            return self.page("Sign in", "<form method=post action=/login><label>Token "
                             "<input type=password name=token autocomplete=off></label> <button>Sign in</button>"
                             f"{alt}</form>", None, None)

        async def login_post(request: Request) -> Response:
            if self.bearer:
                return PlainTextResponse("Sign in through the company's sign-in proxy.", 401)
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
                return PlainTextResponse("This sign-in came from another site.", 403)
            form = await request.form()
            creds = None if form.get("as_git") else str(form.get("token", ""))
            s = Session(creds)
            if self.caller(s) is None:
                return self.page("Sign in", "<p class=refused>That does not sign in a person here. Check the token, "
                                 "or ask whoever runs this shell to add you.</p><p><a href=/login>Try again</a></p>",
                                 None, None)
            sid = secrets.token_urlsafe(32)
            self.sessions[sid] = s
            r = RedirectResponse("/", 303)
            r.set_cookie(COOKIE, sid, httponly=True, samesite="strict", secure=self.secure_cookie, path="/")
            return r

        async def logout(request: Request) -> Response:
            s = self.session(request)
            if s is None or await self.checked_form(request, s) is None:
                return PlainTextResponse("Not signed out: the form did not come from this session.", 403)
            self.sessions.pop(request.cookies.get(COOKIE, ""), None)
            r = RedirectResponse("/login", 303)
            r.delete_cookie(COOKIE, path="/")
            return r

        def signed_in(handler):
            async def run(request: Request) -> Response:
                s = self.session(request)
                c = self.caller(s)
                if c is None:
                    if self.bearer:
                        return PlainTextResponse("Not signed in: no valid bearer token for a person.", 401)
                    return RedirectResponse("/login", 303)
                return await handler(request, s, c)
            return run

        async def home(request: Request, s: Session, c: Caller) -> Response:
            return self.page("Overview", self.home(), s, c)

        async def listing(request: Request, s: Session, c: Caller) -> Response:
            obj = request.path_params["obj"]
            if obj not in self.d.objects:
                return self.page("Not found", f"<p>No object type {esc(obj)}.</p>", s, c)
            return self.page(obj, self.listing(obj, request.query_params.get("state")), s, c)

        async def detail(request: Request, s: Session, c: Caller) -> Response:
            obj, oid = request.path_params["obj"], request.path_params["oid"]
            found = self.ex.lookup(oid)
            if obj not in self.d.objects or found is None or found[0] != obj:
                return self.page("Not found", f"<p>No {esc(obj)} {esc(oid)}.</p>", s, c)
            return self.page(f"{obj} {oid}", self.detail(obj, oid, c), s, c)

        return Starlette(routes=[
            Route("/login", login_get, methods=["GET"]), Route("/login", login_post, methods=["POST"]),
            Route("/logout", logout, methods=["POST"]),
            Route("/", signed_in(home)), Route("/o/{obj}", signed_in(listing)),
            Route("/o/{obj}/{oid}", signed_in(detail)),
        ])


CSS = """
body{font:15px/1.45 system-ui,sans-serif;margin:0;color:#1b1b1f;background:#fff}
header{display:flex;gap:1rem;align-items:center;flex-wrap:wrap;padding:.6rem 1rem;border-bottom:1px solid #ddd}
header nav{display:flex;gap:.8rem;flex:1;flex-wrap:wrap} .home{font-weight:600} .who{color:#555}
main{padding:1rem;max-width:72rem} table{border-collapse:collapse;width:100%;margin:.5rem 0}
th,td{border-bottom:1px solid #e4e4e7;padding:.35rem .5rem;text-align:left;vertical-align:top}
th{font-weight:600;background:#f6f6f7} a{color:#1d4ed8} .on{font-weight:600} .inline{display:inline}
.refused{color:#b91c1c} .ok{color:#15803d} .why{color:#555;font-size:.92em} section{margin:1.2rem 0} .empty{color:#666} button{font:inherit}
@media (prefers-color-scheme:dark){body{background:#151518;color:#e8e8ea}header{border-color:#333}
th{background:#202024}th,td{border-color:#2c2c30}a{color:#8ab4ff}.who,.empty{color:#aaa}}
"""


def build_app(ex: Execution, *, bearer: bool = False, secure_cookie: bool = False) -> Starlette:
    return Shell(ex, bearer=bearer, secure_cookie=secure_cookie).app()


__all__ = ["COOKIE", "Shell", "build_app"]
