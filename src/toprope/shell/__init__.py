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
import json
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

from .representation import DetailView, Representation
from ..exec import Execution
from ..identity import Caller
from ..visibility import hidden

COOKIE = "toprope_session"


def esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


@dataclass
class Session:
    credentials: str | None             # what the person signed in with (None: the git identity)
    form_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))


class Shell:
    """The pages, the sign-in and the sessions of one declaration served over Execution."""

    def __init__(self, ex: Execution, *, bearer: bool = False, secure_cookie: bool = False,
                 representation: Representation | None = None):
        """`bearer`: credentials come as `Authorization: Bearer` on every request (a shared host
        behind the company's sign-in proxy). Otherwise a person signs in once, into a session.
        `representation`: a base representation that refines the views and forms (ADR-0068 §3)."""
        self.ex, self.d = ex, ex.d
        self.rep = representation or Representation("defaults")
        self.bearer, self.secure_cookie = bearer, secure_cookie
        self.sessions: dict[str, Session] = {}
        # Operation runs started here: run id -> (operation, params, who, results). Kept in this
        # process: a run's steps are in the store, and running it again with its id resumes it.
        self.runs: dict[str, dict[str, Any]] = {}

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

    async def checked_form(self, request: Request, s: Session) -> dict[str, list[str]] | None:
        """The posted form (each field's values), if it carries this session's form token."""
        form = await request.form()
        if not secrets.compare_digest(str(form.get("form_token", "")), s.form_token):
            return None
        return {k: [str(v) for v in form.getlist(k)] for k in form if k != "form_token"}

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

    def views(self, obj: str, c: Caller) -> list[tuple[str, dict[str, Any]]]:
        """The objects of a type the caller may read, as it may see them (ADR-0073 §2)."""
        return [(oid, st) for oid in self.ids(obj) if (st := self.ex.view(oid, c)) is not None]

    def sees_all(self, oid: str, c: Caller) -> bool:
        """Whether the caller may read every property of `oid`: what others wrote about it (their
        params, their refusals) may carry any of them."""
        found = self.ex.lookup(oid)
        return (found is not None and self.ex.view(oid, c) is not None
                and not hidden(self.d, found[0], c, self.ex.may_read))

    def home(self, c: Caller) -> str:
        rows = []
        for obj, spec in self.d.objects.items():
            if not self.ex.may_read(obj, None, c):
                continue
            f = self.state_field(obj)
            counts: dict[str, int] = {}
            seen = self.views(obj, c)
            ids = [oid for oid, _ in seen]
            for _, v in seen:
                st = v.get(f, "hidden") if f else None
                counts[str(st)] = counts.get(str(st), 0) + 1
            by_state = ", ".join(f"{esc(k)}: {v}" for k, v in sorted(counts.items())) if f else ""
            rows.append(f"<tr><td><a href='/o/{quote(obj)}'>{esc(obj)}</a></td><td>{len(ids)}</td>"
                        f"<td>{by_state}</td><td>{esc(spec.description or '')}</td></tr>")
        work = []
        for obj in self.d.objects:
            if not any(a.approvals for a in self.d.actions.values() if a.target == obj):
                continue
            for oid, _ in self.views(obj, c):
                for name, _, mine, missing in self.open_approvals(oid):
                    work.append(f"<li><a href='{self.href(obj, oid)}'>{esc(obj)} {esc(oid)}</a>: {esc(name)}, "
                                f"{len(mine)} approval(s); still needed: {esc(missing)}</li>")
        work += [f"<li><a href='/runs/{quote(rid)}'>{esc(r['name'])} {esc(rid)}</a>: {esc(self.run_status(r))}</li>"
                 for rid, r in self.runs.items() if self.run_status(r) != "done"]
        return ("<table><thead><tr><th>Object</th><th>Count</th><th>By state</th><th>What it is</th></tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table>"
                + (f"<h2>Open work</h2><ul>{''.join(work)}</ul>" if work else "")
                + ("<p><a href='/ops'>Operations</a></p>" if self.d.operations else "")
                + ("<details><summary>Parts of the representation not used yet</summary><ul>"
                   + "".join(f"<li>{esc(x)}</li>" for x in self.rep.not_used) + "</ul></details>" if self.rep.not_used else ""))

    def listing(self, obj: str, state: str | None, c: Caller) -> str:
        f = self.state_field(obj)
        gone = hidden(self.d, obj, c, self.ex.may_read)
        f = None if f in gone else f
        props = [p for p in self.d.objects[obj].properties if p != f and p not in gone]
        links = [n for n, l in self.d.links.items() if l.from_ == obj]
        view = self.rep.lists.get(obj)
        cols = ["id"] + ([f] if f else []) + props + links
        if view and view.columns:
            cols = ["id"] + [k for k in view.columns if k != "id" and k not in gone]
        objs = self.views(obj, c)
        filt = ""
        if f:
            states = sorted({str(st.get(f)) for _, st in objs})
            filt = ("<p class=filter>State: " + " ".join(
                f"<a href='/o/{quote(obj)}?state={quote(x)}'{' class=on' if x == state else ''}>{esc(x)}</a>" for x in states)
                + (f" <a href='/o/{quote(obj)}'>all</a>" if state else "") + "</p>")
        if state and f:
            objs = [(oid, st) for oid, st in objs if str(st.get(f)) == state]
        if view and view.sort and view.sort.lstrip("-") not in gone:
            key = view.sort.lstrip("-")
            objs.sort(key=lambda x: (x[1].get(key) is None, str(x[1].get(key) if key != "id" else x[0])),
                      reverse=view.sort.startswith("-"))
        head = "".join(f"<th>{esc(c)}</th>" for c in cols)
        def td(oid: str, st: dict, c: str) -> str:
            if c == "id":
                return f"<td><a href='{self.href(obj, oid)}'>{esc(oid)}</a></td>"
            if c in links:
                return f"<td>{self.linked(self.d.links[c].to, st.get(c))}</td>"
            return f"<td>{esc(self.cell(st.get(c)))}</td>"
        def table(rows: list[tuple[str, dict]]) -> str:
            body = "".join("<tr>" + "".join(td(oid, st, c) for c in cols) + "</tr>" for oid, st in rows)
            return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
        if view and view.group_by and view.group_by not in gone and objs:
            groups: dict[str, list[tuple[str, dict]]] = {}
            for oid, st in objs:
                groups.setdefault(self.cell(st.get(view.group_by)), []).append((oid, st))
            tables = "".join(f"<h2>{esc(view.group_by)}: {esc(g or '(none)')}</h2>" + table(rows)
                             for g, rows in groups.items())
        else:
            tables = table(objs)
        desc = self.d.objects[obj].description
        return ((f"<p>{esc(desc)}</p>" if desc else "") + filt + tables
                + ("" if objs else "<p class=empty>None.</p>"))

    @staticmethod
    def href(obj: str, oid: str) -> str:
        return f"/o/{quote(obj)}/{quote(oid, safe='')}"

    def linked(self, obj: str, v: Any) -> str:
        """A link field's value, each id a link to its object."""
        ids = v if isinstance(v, list) else ([] if v is None else [v])
        return ", ".join(f"<a href='{self.href(obj, str(i))}'>{esc(i)}</a>" for i in ids)

    def detail(self, obj: str, oid: str, caller: Caller) -> str:
        st = self.ex.view(oid, caller) or {}
        props = self.d.objects[obj].properties
        gone = hidden(self.d, obj, caller, self.ex.may_read)
        def row(k: str) -> str:
            if k == "id":
                return f"<tr><th>id</th><td>{esc(oid)}</td><td></td></tr>"
            if k in gone:
                return f"<tr><th>{esc(k)}</th><td class=why>hidden from you</td><td></td></tr>"
            if k in props:
                p = props[k]
                return (f"<tr><th>{esc(k)}</th><td>{esc(self.cell(st.get(k)))}</td><td class=why>"
                        f"{esc(p.type or 'one of ' + ', '.join(p.enum or []))}{', optional' if p.optional else ''}</td></tr>")
            return f"<tr><th>{esc(k)}</th><td>{self.linked(self.d.links[k].to, st.get(k))}</td><td>link to {esc(self.d.links[k].to)}</td></tr>"
        every = list(props) + [n for n, l in self.d.links.items() if l.from_ == obj]
        sections = (self.rep.details.get(obj) or DetailView()).sections or [("Fields", every)]
        shown = {k for _, fs in sections for k in fs}
        if any(k not in shown for k in every):
            sections = [*sections, ("Other fields", [k for k in every if k not in shown])]
        out = [f"<section><h2>{esc(title)}</h2><table class=kv><tbody>{''.join(row(k) for k in fs)}</tbody></table></section>"
               for title, fs in sections]
        refs = []
        for n, l in self.d.links.items():
            if l.to != obj:
                continue
            hits = [r for r, v in self.views(l.from_, caller)
                    if (lambda x: x == oid or (isinstance(x, list) and oid in x))(v.get(n))]
            if hits:
                refs.append(f"<tr><th>{esc(l.from_)} by {esc(n)}</th><td>"
                            + ", ".join(f"<a href='{self.href(l.from_, r)}'>{esc(r)}</a>" for r in hits) + "</td></tr>")
        if refs:
            out.append(f"<section><h2>Pointing here</h2><table class=kv><tbody>{''.join(refs)}</tbody></table></section>")
        out.append(self.approvals_panel(oid, caller))
        out.append(self.actions_table(oid, caller))
        out.append(self.history(oid, caller))
        return "".join(out)

    def open_approvals(self, oid: str) -> list[tuple[str, dict[str, Any], list[dict[str, Any]], str]]:
        """Approvals collected on `oid` since it last changed, per action and params (they count
        only for the same params): (action, params, the approvals, what is still needed)."""
        from ..semantics.interpreter import Interpreter
        groups: dict[str, tuple[str, dict[str, Any], list[dict[str, Any]]]] = {}
        for e in self.ex._model.approvals(oid):
            p = e.payload
            key = json.dumps([p.get("action"), p.get("params")], sort_keys=True, default=str)
            groups.setdefault(key, (p.get("action"), p.get("params") or {}, []))[2].append(p)
        return [(name, params, mine, Interpreter._missing(self.d.actions[name].approvals, mine))
                for name, params, mine in groups.values() if self.d.actions[name].approvals]

    def approvals_panel(self, oid: str, c: Caller) -> str:
        whole = self.sees_all(oid, c)            # params may carry a value the caller may not read
        def shown(params: dict[str, Any]) -> str:
            return "; ".join(f"{k}: {self.cell(v)}" for k, v in params.items()) if whole else "hidden from you"
        rows = [f"<tr><th>{esc(name)}</th><td>{esc(shown(params))}</td><td>" + ", ".join(
                    f"{esc(p.get('person'))} ({esc(', '.join(p.get('counts') or []))})" for p in mine)
                + f"</td><td>Still needed: {esc(missing)}</td></tr>" for name, params, mine, missing in self.open_approvals(oid)]
        return ("<section><h2>Approvals in progress</h2><table><thead><tr><th>Action</th><th>With</th>"
                "<th>Approved by</th><th></th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
                "<p class=why>Approvals count for the same params, once per person, and any change to this object "
                "resets them.</p></section>") if rows else ""

    def param_input(self, name: str, spec: Any, value: str = "") -> str:
        """One form field for a declared param."""
        req = "" if spec.optional else " required"
        label = f"<label>{esc(name)}{'' if spec.optional else ' *'} "
        if spec.enum or spec.ref or spec.type == "boolean":
            opts = (spec.enum if spec.enum else self.ids(spec.ref) if spec.ref else ["true", "false"])
            many = " multiple" if spec.many else ""
            blank = "" if (spec.many or not spec.optional) else "<option value=''>(none)</option>"
            return (label + f"<select name='{esc(name)}'{many}{req}>{blank}"
                    + "".join(f"<option{' selected' if o == value else ''}>{esc(o)}</option>" for o in opts)
                    + "</select></label>")
        kind = {"integer": "number", "number": "number", "datetime": "datetime-local"}.get(spec.type or "", "text")
        step = " step=1" if spec.type == "integer" else " step=any" if spec.type == "number" else ""
        hint = " <span class=why>(several: separate with commas)</span>" if spec.many else ""
        return label + f"<input name='{esc(name)}' type={kind}{step} value='{esc(value)}'{req}>{hint}</label>"

    @staticmethod
    def parse_params(specs: dict[str, Any], form: dict[str, list[str]]) -> dict[str, Any]:
        """The params as the gate takes them, from the form. A declared param's value is typed
        when it parses; anything else (an undeclared field, a value that does not parse) goes to
        the gate as posted, so the gate's own refusal is what the person sees (ADR-0068 §4)."""
        out: dict[str, Any] = {}
        for name, raw in form.items():
            if name.startswith("_"):
                continue
            spec = specs.get(name)
            if spec is None:
                out[name] = raw if len(raw) > 1 else raw[0]
                continue
            raw = [v for v in raw if v != ""]
            if spec.many and len(raw) == 1 and not (spec.enum or spec.ref):
                raw = [x.strip() for x in raw[0].split(",") if x.strip()]
            if not raw:
                if spec.many and form.get("_many_" + name):
                    out[name] = []                           # an explicitly empty list
                continue                                     # missing: the gate says if it is required
            vals = []
            for v in raw:
                try:
                    vals.append(Shell.typed(spec.type, v))
                except (ValueError, KeyError):
                    vals.append(v)
            out[name] = vals if spec.many else vals[0]
        return out

    @staticmethod
    def typed(kind: str | None, v: str) -> Any:
        if kind == "integer":
            return int(v)
        if kind == "number":
            return float(v)
        if kind == "boolean":
            return {"true": True, "false": False}[v]
        return v

    def outcome(self, o: Any) -> str:
        """The gate's outcome in words, and as the gate returned it (what MCP returns)."""
        from ..adapters.mcp import outcome_json
        raw = ("<details><summary>What the gate returned</summary><pre id=outcome>"
               f"{esc(json.dumps(outcome_json(o), indent=1, sort_keys=True, default=str))}</pre></details>")
        if o.status == "ok":
            return "<p class=ok data-status=ok>Done.</p>" + raw
        if o.status == "pending":
            return (f"<p class=pending data-status=pending>Recorded, waiting for more approvals.</p>"
                    f"<p class=why>{esc(o.reason)}</p>" + raw)
        return (f"<p class=refused data-status='{esc(o.status)}'>Refused ({esc(o.code)}).</p>"
                f"<p class=why>{esc(o.reason)}</p>" + raw)

    def action_form(self, obj: str, oid: str | None, name: str, s: Session,
                    values: dict[str, list[str]] | None = None) -> str:
        """The form for one action: on `oid`, or, for an action that creates, with the new id."""
        a = self.d.actions[name]
        rf = self.rep.forms.get(name)
        order = [p for p in (rf.fields if rf and rf.fields else []) if p in a.params]
        order += [p for p in a.params if p not in order]
        fields = (f"<p><label>id of the new {esc(obj)} * <input name=_new_id required></label></p>"
                  if oid is None else "") + "".join(f"<p>{self.param_input(p, a.params[p], ((values or {}).get(p) or [''])[0])}</p>"
                                                    for p in order)
        if rf and rf.confirm:     # a check in the browser only: the gate decides, with or without it
            fields += f"<p><label><input type=checkbox name=_confirm required> {esc(rf.confirm)}</label></p>"
        checks = "".join(f"<li>{esc(pre.reason)}</li>" for pre in a.preconditions)
        appr = ""
        if a.approvals is not None:
            appr = ("<p class=why>Needs approvals: " + esc(self.ex._model.interp._missing(a.approvals, []))
                    + ". Each approval but the last is recorded and changes nothing.</p>")
        return (f"<p>{esc(a.description)}</p>{appr}"
                + (f"<p class=why>Checked when you submit:</p><ul>{checks}</ul>" if checks else "")
                + f"<form method=post><input type=hidden name=form_token value='{esc(s.form_token)}'>"
                f"<input type=hidden name=_key value='{esc(secrets.token_urlsafe(16))}'>{fields}"
                f"<p><button>{esc(name)}</button> <a href='{self.href(obj, oid) if oid else '/o/' + quote(obj)}'>Back</a>"
                "</p></form>")

    def operations(self, c: Caller) -> str:
        rows = []
        for name, op in self.d.operations.items():
            may = bool(set(c.actor.roles) & set(op.actor))
            rows.append(f"<tr><th>{esc(name)}</th><td>{esc(op.description)}</td><td>{esc(', '.join(op.actor))}</td><td>"
                        + (f"<a href='/ops/{quote(name)}'>Start</a>" if may else "<span class=why>not your role</span>")
                        + "</td></tr>")
        runs = [f"<tr><td><a href='/runs/{quote(rid)}'>{esc(rid)}</a></td><td>{esc(r['name'])}</td><td>{esc(r['by'])}</td>"
                f"<td>{esc(self.run_status(r))}</td></tr>" for rid, r in reversed(list(self.runs.items()))]
        return ("<table><thead><tr><th>Operation</th><th>What it does</th><th>Started by</th><th></th></tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table>"
                + ("<h2>Runs started here</h2><table><thead><tr><th>Run</th><th>Operation</th><th>By</th><th>Where it is</th>"
                   f"</tr></thead><tbody>{''.join(runs)}</tbody></table>" if runs else ""))

    def run_status(self, r: dict[str, Any]) -> str:
        res = r["results"]
        bad = next((x for x in res if x.get("status") != "ok"), None)
        if bad is not None:
            return f"stopped at step {bad.get('step', '?')}: {bad.get('status')} {bad.get('code') or ''}".strip()
        return "done"

    def run_page(self, rid: str, s: Session, c: Caller) -> str:
        r = self.runs[rid]
        def why(x: dict[str, Any]) -> str:          # written for who ran it, with what they could read
            on = x.get("item") or x.get("target")
            ok = r["by"] == c.actor.id or (isinstance(on, str) and self.sees_all(on, c))
            return (x.get("reason") or "") if ok else "hidden from you"
        rows = "".join(f"<tr><td>{esc(x.get('step'))}</td><td>{esc(x.get('action'))}</td><td>{esc(x.get('item') or x.get('target') or '')}</td>"
                       f"<td>{esc(x.get('status'))} {esc(x.get('code') or '')}</td><td class=why>{esc(why(x))}</td></tr>"
                       for x in r["results"])
        again = ""
        if self.run_status(r) != "done":
            again = (f"<form method=post action='/runs/{quote(rid)}/resume'><input type=hidden name=form_token value='{esc(s.form_token)}'>"
                     "<button>Run it again from where it stopped</button></form>")
        return (f"<p>{esc(r['name'])}, started by {esc(r['by'])}, with {esc(r['params'])}. Where it is: "
                f"<b>{esc(self.run_status(r))}</b></p><table><thead><tr><th>Step</th><th>Action</th><th>On</th><th>Outcome</th>"
                f"<th>Why</th></tr></thead><tbody>{rows}</tbody></table>{again}")

    def actions_table(self, oid: str, caller: Caller) -> str:
        rows = []
        options = self.ex.action_options(oid, caller)
        found = self.ex.lookup(oid)
        chosen = (self.rep.details.get(found[0]) or DetailView()).actions if found else None
        if chosen is not None:                      # the representation picks which, and their order
            options = {a: options[a] for a in chosen if a in options}
        for name, why in options.items():
            a = self.d.actions[name]
            what = (f"<a class=ok href='{self.href(self.ex.lookup(oid)[0], oid)}/do/{quote(name)}'>You may</a>" if why is None else
                    f"<span class=refused>Refused ({esc(why[0])})</span><div class=why>{esc(why[1])}</div>")
            rows.append(f"<tr><th>{esc(name)}</th><td>{esc(a.description)}</td><td>{what}</td></tr>")
        return ("<section><h2>What you may do</h2>"
                + (f"<table class=kv><tbody>{''.join(rows)}</tbody></table>" if rows else "<p class=empty>No action acts on it.</p>")
                + "</section>")

    def history(self, oid: str, c: Caller) -> str:
        rows = []
        for e in self.ex.view_history(oid, c):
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
            return self.page("Overview", self.home(c), s, c)

        async def listing(request: Request, s: Session, c: Caller) -> Response:
            obj = request.path_params["obj"]
            if obj not in self.d.objects or not self.ex.may_read(obj, None, c):
                return self.page("Not found", f"<p>No object type {esc(obj)}.</p>", s, c)
            new = [n for n, a in self.d.actions.items() if a.creates == obj]
            make = ("<p>New: " + " ".join(f"<a href='/o/{quote(obj)}/new/{quote(n)}'>{esc(n)}</a>" for n in new)
                    + "</p>") if new else ""
            return self.page(obj, make + self.listing(obj, request.query_params.get("state"), c), s, c)

        async def detail(request: Request, s: Session, c: Caller) -> Response:
            obj, oid = request.path_params["obj"], request.path_params["oid"]
            found = self.ex.lookup(oid)
            if obj not in self.d.objects or found is None or found[0] != obj or self.ex.view(oid, c) is None:
                return self.page("Not found", f"<p>No {esc(obj)} {esc(oid)}.</p>", s, c)
            return self.page(f"{obj} {oid}", self.detail(obj, oid, c), s, c)

        def forbidden() -> Response:
            return PlainTextResponse("The form did not come from this session: reload the page and submit again.", 403)

        async def act(request: Request, s: Session, c: Caller) -> Response:
            obj, name = request.path_params["obj"], request.path_params["action"]
            oid = request.path_params.get("oid")
            a = self.d.actions.get(name)
            creating = oid is None
            if a is None or (a.creates if creating else a.target) != obj:
                return self.page("Not found", f"<p>No {esc(name)} {'for' if creating else 'on'} {esc(obj)}"
                                 f"{'' if creating else ' ' + esc(oid)}.</p>", s, c)
            title = f"{name}" if creating else f"{name} on {oid}"
            if request.method == "GET":
                found = None if creating else self.ex.lookup(oid)
                if not creating and (found is None or found[0] != obj or self.ex.view(oid, c) is None):
                    return self.page("Not found", f"<p>No {esc(name)} on {esc(obj)} {esc(oid)}.</p>", s, c)
                return self.page(title, self.action_form(obj, oid, name, s), s, c)
            form = await self.checked_form(request, s)
            if form is None:
                return forbidden()
            if creating:
                oid = (form.pop("_new_id", None) or [""])[0]
            # A post goes to the gate as it is: an object that is not there, or a value that does
            # not fit, is the gate's to refuse (ADR-0068 §4).
            o = self.ex.submit(s.credentials, name, oid, self.parse_params(a.params, form), (form.get("_key") or [None])[0])
            back = self.href(obj, oid) if self.ex.lookup(oid) else f"/o/{quote(obj)}"
            return self.page(title, self.outcome(o) + f"<p><a href='{back}'>Back</a></p>", s, c)

        async def ops(request: Request, s: Session, c: Caller) -> Response:
            return self.page("Operations", self.operations(c), s, c)

        async def op(request: Request, s: Session, c: Caller) -> Response:
            name = request.path_params["name"]
            spec = self.d.operations.get(name)
            if spec is None:
                return self.page("Not found", f"<p>No operation {esc(name)}.</p>", s, c)
            if request.method == "GET":
                fields = "".join(f"<p>{self.param_input(p, ps)}</p>" for p, ps in spec.params.items())
                return self.page(name, f"<p>{esc(spec.description)}</p><form method=post>"
                                 f"<input type=hidden name=form_token value='{esc(s.form_token)}'>"
                                 f"<input type=hidden name=_run value='{esc(secrets.token_urlsafe(10))}'>{fields}"
                                 f"<p><button>Start {esc(name)}</button></p></form>", s, c)
            form = await self.checked_form(request, s)
            if form is None:
                return forbidden()
            params = self.parse_params(spec.params, form)
            rid = (form.get("_run") or [secrets.token_urlsafe(10)])[0]
            results = self.ex.run_operation(s.credentials, name, params, rid)
            self.runs[rid] = {"name": name, "params": params, "by": c.actor.id, "results": results}
            return RedirectResponse(f"/runs/{quote(rid)}", 303)

        async def run(request: Request, s: Session, c: Caller) -> Response:
            rid = request.path_params["rid"]
            if rid not in self.runs:
                return self.page("Not found", f"<p>No run {esc(rid)} started here.</p>", s, c)
            return self.page(f"Run {rid}", self.run_page(rid, s, c), s, c)

        async def resume(request: Request, s: Session, c: Caller) -> Response:
            rid = request.path_params["rid"]
            if rid not in self.runs:
                return self.page("Not found", f"<p>No run {esc(rid)} started here.</p>", s, c)
            if await self.checked_form(request, s) is None:
                return forbidden()
            r = self.runs[rid]
            r["results"] = self.ex.run_operation(s.credentials, r["name"], r["params"], rid)
            return RedirectResponse(f"/runs/{quote(rid)}", 303)

        return Starlette(routes=[
            Route("/login", login_get, methods=["GET"]), Route("/login", login_post, methods=["POST"]),
            Route("/logout", logout, methods=["POST"]),
            Route("/", signed_in(home)), Route("/o/{obj}", signed_in(listing)),
            Route("/o/{obj}/{oid}", signed_in(detail)),
            Route("/o/{obj}/{oid}/do/{action}", signed_in(act), methods=["GET", "POST"]),
            Route("/o/{obj}/new/{action}", signed_in(act), methods=["GET", "POST"]),
            Route("/ops", signed_in(ops)), Route("/ops/{name}", signed_in(op), methods=["GET", "POST"]),
            Route("/runs/{rid}", signed_in(run)), Route("/runs/{rid}/resume", signed_in(resume), methods=["POST"]),
        ])


CSS = """
body{font:15px/1.45 system-ui,sans-serif;margin:0;color:#1b1b1f;background:#fff}
header{display:flex;gap:1rem;align-items:center;flex-wrap:wrap;padding:.6rem 1rem;border-bottom:1px solid #ddd}
header nav{display:flex;gap:.8rem;flex:1;flex-wrap:wrap} .home{font-weight:600} .who{color:#555}
main{padding:1rem;max-width:72rem} table{border-collapse:collapse;width:100%;margin:.5rem 0}
th,td{border-bottom:1px solid #e4e4e7;padding:.35rem .5rem;text-align:left;vertical-align:top}
th{font-weight:600;background:#f6f6f7} a{color:#1d4ed8} .on{font-weight:600} .inline{display:inline}
.refused{color:#b91c1c} .ok{color:#15803d} .pending{color:#a16207} label{display:inline-block;min-width:14rem} .why{color:#555;font-size:.92em} section{margin:1.2rem 0} .empty{color:#666} button{font:inherit}
@media (prefers-color-scheme:dark){body{background:#151518;color:#e8e8ea}header{border-color:#333}
th{background:#202024}th,td{border-color:#2c2c30}a{color:#8ab4ff}.who,.empty{color:#aaa}}
td,th,pre{overflow-wrap:anywhere} pre{white-space:pre-wrap}
@media (max-width:640px){main{padding:.75rem} label{display:block;min-width:0}
table:not(.kv){display:block;overflow-x:auto} table:not(.kv) :is(td,th){overflow-wrap:normal} table:not(.kv) :is(td,th):not(:last-child){white-space:nowrap} table:not(.kv) td:last-child{min-width:14rem} .kv,.kv tbody,.kv tr,.kv th,.kv td{display:block}
.kv tr{padding:.4rem 0;border-bottom:1px solid #e4e4e7} .kv th,.kv td{border:0;padding:.1rem 0;background:none}
.kv td:empty{display:none} input,select,textarea{max-width:100%;box-sizing:border-box}}
"""


def build_app(ex: Execution, *, bearer: bool = False, secure_cookie: bool = False,
              representation: Representation | None = None) -> Starlette:
    return Shell(ex, bearer=bearer, secure_cookie=secure_cookie, representation=representation).app()


__all__ = ["COOKIE", "Representation", "Shell", "build_app"]
