"""The workspace (ADR-0014, ADR-0017, ADR-0037): draft a declaration from sources, interview its
owner, and confirm. Kernel: every domain's authoring uses it, through kernel services.

Rules it enforces:
- every drafted element cites a real source chunk (`source.ref`), so no rule is unsupported
- agents write only `proposed`: `propose` and `answer` never set `confirmed`
- only a person confirms: `confirm` is called with the channel the confirmation came
  through (`terminal`: the owner's own terminal; `kernel`: a declared action the kernel
  checked was taken by that person), and each confirmation is logged with that channel and who
- local-only sources are listed but their content is never served
- the interview log records every question, answer quote and decision; the usage log
  records which source chunks were served (the drafter records which sources it used)
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from ..decl import Domain, load_yaml, validate_domain
from ..sources import (
    redact,
    DEFAULT_EXCLUDE,
    ELEMENT_KIND,
    SNAPSHOTS,
    Chunk,
    FetchError,
    SourceSpec,
    fetch,
    read,
    stale,
)
from ..errors import fixed

CONFIG = "toprope.workspace.yaml"
LIST_BY_ID = {"invariants", "preconditions", "scenarios"}
UNDECIDED = "undecided"


class AuthoringError(ValueError):
    pass


@dataclass
class Choice:
    """A ready answer to a question (ADR-0049, B1): the decisions it makes, and whether it is the
    one recommended, with why. Choosing it still records the owner's words."""
    id: str
    label: str
    decisions: list[dict[str, Any]]
    recommended: bool = False
    why: str = ""
    skip: str | None = None          # a stage this choice skips, instead of deciding elements

    def as_dict(self) -> dict[str, Any]:
        out = {"id": self.id, "label": self.label, "decisions": self.decisions}
        if self.recommended:
            out |= {"recommended": True, "why": self.why}
        if self.skip:
            out["skip"] = self.skip
        return out


@dataclass
class Question:
    id: str
    kind: str          # purpose | default | row | conflict | confirm
    text: str
    decides: list[str]  # element paths the answer would settle
    priority: float
    choices: list[Choice] = field(default_factory=list)
    subject: str = ""          # what it asks about (an action, a role): kept in the answer log

    def as_dict(self) -> dict[str, Any]:
        out = {"id": self.id, "kind": self.kind, "text": self.text, "decides": self.decides,
               "priority": self.priority}
        if self.choices:
            out["choices"] = [c.as_dict() for c in self.choices]
        return out


def choice_id(qid: str, n: int, decisions: list[dict[str, Any]], skip: str | None = None) -> str:
    """A choice's id names what it decides: if the question's choices change before the answer
    arrives, the old id no longer matches and nothing is applied (#219's review)."""
    digest = hashlib.sha1(json.dumps([decisions, skip], sort_keys=True, default=str).encode()).hexdigest()[:8]
    return f"{qid}/{n}-{digest}"


def choice_share(questions: list[dict[str, Any]]) -> float:
    """The share of questions that offer choices with a recommended one (ADR-0049's target)."""
    if not questions:
        return 0.0
    offered = sum(1 for q in questions if any(c.get("recommended") for c in q.get("choices") or []))
    return offered / len(questions)


def enforced(path: str) -> bool:
    """Whether an answer's decision becomes an enforced element (ADR-0053 §2): an action (its
    actor), its actor or `requires`, a precondition, an outcome rule, an invariant, a matrix cell.
    Purpose, wording, examples, the glossary and scenarios are not counted."""
    segs = path.split(".")
    if segs[0] == "actions" and len(segs) >= 2:
        return len(segs) == 2 or segs[2] in ("actor", "requires", "preconditions")
    if segs[0] in ("rules", "invariants"):
        return True
    return segs[0] == "transitions" and len(segs) == 5 and segs[2] == "matrix"


RULE_KINDS = {"actor", "guard", "limit", "rule", "default", "row", "rest"}   # their answer is a rule, or none


def interview_share(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """ADR-0053's choice target, from an interview log. The denominator is every question whose
    answer became an enforced element or could have (one that decides rules, answered "none"), plus
    every refused or abandoned attempt at one (#242's review: a person who could not give the answer
    they meant must lower the share, not vanish from it). `share` is the answers that offered a
    recommended choice, over that denominator; `by_choice` and `recommended` say how they were given."""
    rows = [e for e in entries if e.get("kind") == "answer" and (any(enforced(p) for p in e.get("decisions") or [])
                                                                  or e.get("qkind") in RULE_KINDS)]
    tried = [e for e in entries if e.get("kind") in ("refused-answer", "abandoned")
             and (e.get("qkind") in RULE_KINDS or e.get("offered"))]
    n = len(rows) + len(tried)
    offered = sum(1 for e in rows if e.get("offered"))
    return {"questions": n, "enforced_questions": sum(1 for e in rows if any(enforced(p) for p in e.get("decisions") or [])),
            "declined": sum(1 for e in rows if not e.get("decisions")),
            "refused": sum(1 for e in tried if e["kind"] == "refused-answer"),
            "abandoned": sum(1 for e in tried if e["kind"] == "abandoned"),
            "offered": offered, "share": offered / n if n else 0.0,
            "by_choice": sum(1 for e in rows if e.get("choice")),
            "recommended": sum(1 for e in rows if e.get("recommended")),
            "open": [e.get("question") for e in rows if not e.get("offered")]}



CHANNELS = ("terminal", "kernel")      # how a person confirms or approves (the MCP elicitation is gone)

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def element_path(path: str) -> list[str]:
    segs = path.split(".")
    if not path or any(not s for s in segs):
        raise AuthoringError(fixed(f"bad element path {path!r}", "write the path as dot-separated names, such as `actions.approve.preconditions`"))
    return segs


def is_element(segs: list[str]) -> bool:
    """Paths whose value carries `source` and `status` (Provenance in decl/models.py)."""
    return ((len(segs) == 2 and segs[0] in ("objects", "links", "actions", "invariants", "rules", "handoffs", "scenarios"))
            or (len(segs) == 4 and segs[0] == "actions" and segs[2] == "preconditions")
            or (len(segs) == 5 and segs[0] == "transitions" and segs[2] == "matrix"))


def _show(x: Any) -> str:
    return yaml.safe_dump(x, sort_keys=False, allow_unicode=True, default_flow_style=False, width=100)


def _bare(el: Any) -> Any:
    """An element without its provenance, as a person reads it. Provenance sits on the element
    itself and on a matrix cell's per-role parts; a property named `status` or `source` deeper
    inside is the element's content and stays (#207's review)."""
    if not isinstance(el, dict):
        return el
    out = {k: v for k, v in el.items() if k not in ("source", "status")}
    if isinstance(out.get("by_role"), dict):
        out["by_role"] = {r: ({k: v for k, v in part.items() if k not in ("source", "status")}
                              if isinstance(part, dict) else part) for r, part in out["by_role"].items()}
    return out


def _words_pattern(words: str) -> re.Pattern:
    """The words as typed, matched whole: case and spacing ignored, never inside another word."""
    parts = [re.escape(w) for w in words.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)", re.IGNORECASE)


def _answer_of(text: str) -> str | None:
    """The owner's answer in an interview line (`question: …`, `answer: …`)."""
    for line in text.splitlines():
        if line.startswith("answer: "):
            return line[len("answer: "):]
    return None


CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _add_fixture(doc: dict, fixture: Any) -> None:
    """Add one example (`{Object: {id: ..., ...}}`), replacing an example with the same id. It
    must fit the draft: a declared object, its own facts, an allowed value for each enum, and no
    personal data or secret, since a real case is asked for (#220's review)."""
    if not (isinstance(fixture, dict) and len(fixture) == 1 and isinstance(next(iter(fixture.values())), dict)):
        raise AuthoringError(fixed("an example is one object, such as `{Order: {id: O-7, ...}}`",
                                   "give one example per decision, as one object with an `id` and its facts"))
    (obj, data), = fixture.items()
    spec = (doc.get("objects") or {}).get(obj)
    if not isinstance(spec, dict):
        raise AuthoringError(fixed(f"no object {obj!r} in the draft", f"use one of {', '.join(doc.get('objects') or {})}"))
    if not isinstance(data.get("id"), (str, int)) or isinstance(data.get("id"), bool) or data.get("id") == "":
        raise AuthoringError(fixed(f"the {obj} example has no id", "give it an `id`, such as O-7"))
    props = spec.get("properties") or {}
    links = {n for n, ln in (doc.get("links") or {}).items() if isinstance(ln, dict) and ln.get("from") == obj}
    unknown = sorted(set(data) - set(props) - links - {"id"})
    if unknown:
        raise AuthoringError(fixed(f"{obj} has no fact {', '.join(unknown)}",
                                   f"use its facts: {', '.join(props) or '(none yet)'}; or add the fact first"))
    for k, v in data.items():
        enum = (props.get(k) or {}).get("enum") if isinstance(props.get(k), dict) else None
        if enum and v not in enum:
            raise AuthoringError(fixed(f"{obj}.{k} is {v!r}, not one of {', '.join(map(str, enum))}",
                                       f"use one of {', '.join(map(str, enum))}"))
        if isinstance(v, str) and (redact(v)[1] or CARD.search(v)):
            raise AuthoringError(fixed(f"{obj}.{k} looks like personal data or a secret",
                                       "use a made-up value with the same shape; examples are kept in git"))
    fixtures = doc.setdefault("world", {}).setdefault("fixtures", [])
    clash = [next(iter(f)) for f in fixtures if isinstance(f, dict) and f and next(iter(f)) != obj
             and (next(iter(f.values())) or {}).get("id") == data["id"]]
    if clash:
        raise AuthoringError(fixed(f"id {data['id']!r} is already {_a(clash[0])} example", "give the example its own id"))
    fixtures[:] = [f for f in fixtures if not (isinstance(f, dict) and (f.get(obj) or {}).get("id") == data["id"])]
    fixtures.append({obj: data})


def _like(d: Domain, obj: str, field_: str, state: str) -> str:
    """`(like O1: total 10)`: a real example in that state, when the owner gave one (B2). Only
    numbers, yes/no and enum facts are shown: free text may hold what nobody should repeat."""
    props = d.objects[obj].properties if obj in d.objects else {}

    def shown(k: str) -> bool:
        p_ = props.get(k)
        return p_ is not None and (getattr(p_, "enum", None) or getattr(p_, "type", None) in ("number", "integer", "boolean"))
    for f in d.world.fixtures:
        data = f.get(obj) if isinstance(f, dict) else None
        if isinstance(data, dict) and data.get(field_) == state:
            facts = ", ".join(f"{k} {v}" for k, v in data.items() if k not in ("id", field_) and shown(k))
            return f" (like {data.get('id')}" + (f": {facts})" if facts else ")")
    return ""


def _a(word: str) -> str:
    return f"{'an' if word[:1].lower() in 'aeiou' else 'a'} {word}"


def _check_named(name: str, value: dict[str, Any], doc: dict[str, Any]) -> None:
    """An action named without its actor: it needs a description and the thing it acts on."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name):
        raise AuthoringError(fixed(f"{name!r} is not an action name", "use letters, digits and `_`, such as `approve_leave`"))
    if not isinstance(value.get("description"), str) or not value["description"].strip():
        raise AuthoringError(fixed(f"the action {name} has no description", "say what it does, in a few words"))
    objects = doc.get("objects") or {}
    on = value.get("target") or value.get("creates")
    if on not in objects:
        raise AuthoringError(fixed(f"the action {name} acts on {on!r}, which is not a thing in the draft",
                                   f"name one of {', '.join(objects) or '(none yet: answer the cast first)'}"))


def _target(cell: Any) -> str | None:
    """The state a matrix cell moves to, or None if it does not allow the action."""
    if isinstance(cell, str):
        return None if cell in ("n/a", UNDECIDED) else cell
    return getattr(cell, "to", None)


def _recommend(tr: Any, state: str, action: str, obj: str) -> tuple[Any, str, str]:
    """A recommended cell, its label and why (ADR-0049, B1). Allowing is recommended only when
    every other state has decided the action, each as a plain move to the same state: no refusal,
    no `n/a`, no per-role cell anywhere in its column (#219's review). Otherwise refused, the safe
    default."""
    others = [row.get(action, UNDECIDED) for s, row in tr.matrix.items() if s != state]
    plain = [c for c in others if isinstance(c, str) and c not in ("n/a", UNDECIDED)] + \
        [c.to for c in others if type(c).__name__ == "Target"]
    if others and len(plain) == len(others) and len(set(plain)) == 1:
        to = plain[0]
        return to, f"moves it to {to}", f"from every other state, it moves it to {to}, for every role"
    return ({"deny": f"Not while {_a(obj)} is {state}."}, "refused",
            "refusing is the safe default (fail-closed): a reviewed change can open it later")


def _moves(d: Domain, obj: str, tr: Any, name: str, a: Any, undecided: list[str]) -> list[tuple[str, str, str, bool, str]]:
    """Moves to offer for a whole column (ADR-0053 §2): to the stage named after the action's verb
    (`approved` for “Approve the request”, `paid` for “Pay the order”), from every undecided stage.
    Recommended from the last stage the owner listed before it that is not the outcome of a rival
    decision (`rejected` for an approval, `approved` for a refusal): `submitted`, named after the
    step that leads to the decision, stays a candidate. Empty when no stage is named after the verb."""
    from .ruling import ALLOWING, REFUSING, stem, verbs
    states = list(tr.matrix)
    mine = verbs(name, a)
    to = next((s for s in states if stem(s) in mine), None)
    if to is None:
        return []
    kind = mine & ALLOWING and ALLOWING or mine & REFUSING and REFUSING or set()
    rival = ALLOWING if kind is REFUSING else REFUSING if kind is ALLOWING else set()
    rivals = {stem(s) for s in states for n, x in d.actions.items()
              if n != name and x.target == obj and stem(s) in verbs(n, x) and verbs(n, x) & rival}
    before = [s for s in states[:states.index(to)] if stem(s) not in rivals]
    best = before[-1] if before else None
    out = []
    for frm in [s for s in undecided if s != to]:
        rec = frm == best
        out.append((f"from {frm} it moves it to {to}; refused in every other open stage", frm, to, rec,
                    f"the stage {to!r} is named after “{a.description.rstrip('.')}”, and {frm} is the last stage you "
                    "listed before it that is not another decision's outcome" if rec else ""))
    return out


def _get(doc: Any, segs: list[str]) -> Any:
    cur = doc
    for i, s in enumerate(segs):
        if isinstance(cur, list) and segs[i - 1] in LIST_BY_ID:
            cur = next((x for x in cur if isinstance(x, dict) and x.get("id") == s), None)
        elif isinstance(cur, dict):
            cur = cur.get(s)
        else:
            return None
        if cur is None:
            return None
    return cur


def _set(doc: dict, segs: list[str], value: Any) -> None:
    cur: Any = doc
    for i, s in enumerate(segs[:-1]):
        nxt_is_list = s in LIST_BY_ID
        if isinstance(cur, list):
            item = next((x for x in cur if isinstance(x, dict) and x.get("id") == s), None)
            if item is None:
                item = {"id": s}
                cur.append(item)
            cur = item
            continue
        if s not in cur or cur[s] is None:
            cur[s] = [] if nxt_is_list else {}
        cur = cur[s]
    last = segs[-1]
    if isinstance(cur, list) and value is not None and not isinstance(value, dict):
        raise AuthoringError(fixed(f"{'.'.join(segs)}: an item of {segs[-2]} must be an object", "give the item as a mapping, such as `{id: x, check: ...}`"))
    if isinstance(cur, list):
        idx = next((k for k, x in enumerate(cur) if isinstance(x, dict) and x.get("id") == last), None)
        if value is None:
            if idx is not None:
                cur.pop(idx)
        elif idx is None:
            cur.append({**value, "id": last})
        else:
            cur[idx] = {**value, "id": last}
    elif value is None:
        cur.pop(last, None)
    else:
        cur[last] = value


def _demote_enclosing(doc: dict, segs: list[str], source: dict[str, Any]) -> None:
    """A change inside an element (`actions.verify.effects`) changes the element: it is proposed
    again, citing the change's source, so a person confirms it. Otherwise an agent could rewrite
    a confirmed element's parts while it still reads `confirmed`."""
    for k in range(len(segs) - 1, 1, -1):
        if is_element(segs[:k]):
            el = _get(doc, segs[:k])
            if isinstance(el, dict):
                el["status"], el["source"] = "proposed", source
            return


def _no_provenance_path(segs: list[str]) -> None:
    """`source` and `status` are set by the tool, never written directly: otherwise an agent
    could write `actions.X.status: confirmed` (only a person confirms)."""
    if segs[0] != "glossary" and segs[-1] in ("status", "source") and len(segs) > 1 and segs[-2] != "properties":
        raise AuthoringError(fixed(f"{'.'.join(segs)}: provenance is set by the tool; propose the element itself", "propose the element at its own path; the tool records its source and status"))


def _demote(v: Any) -> Any:
    """Agents never write `confirmed`, at any depth (nested preconditions, by_role denies)."""
    if isinstance(v, dict):
        return {k: ("proposed" if k == "status" and x == "confirmed" else _demote(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_demote(x) for x in v]
    return v


class Workspace:
    def __init__(self, root: str | Path):
        """`root` is a workspace directory (with `toprope.workspace.yaml`), or a workspace file
        itself, so that one directory can hold several domains' workspaces (e.g. the two self
        domains reading the same repository)."""
        given = Path(root).resolve()
        if given.is_file():
            self.root, cfg_path = given.parent, given
        else:
            self.root, cfg_path = given, given / CONFIG
        if not cfg_path.exists():
            raise AuthoringError(fixed(f"no {CONFIG} in {self.root}", "check the path given by `--workspace` or by `workspace:` in toprope.yaml; it names a workspace file or its directory"))
        cfg = load_yaml(cfg_path.read_text()) or {}
        self.domain_path = self.root / cfg["domain"]
        # the company's binding on the domain (ADR-0071): committed with it (ADR-0072 §4)
        self.binding_path = self.root / cfg["binding"] if cfg.get("binding") else None
        self.log_path = self.root / cfg.get("interview_log", "interview/log.jsonl")
        self.usage_path = self.root / cfg.get("usage_log", "interview/sources-used.jsonl")
        self.budget_minutes = cfg.get("budget_minutes")
        es = cfg.get("event_store")
        self.event_store = (f"sqlite:{self.root / es[7:]}" if es and es.startswith("sqlite:") else es)
        self.exclude = tuple(DEFAULT_EXCLUDE) + tuple(cfg.get("exclude", []))
        self.extra = [(r["name"], re.compile(r["pattern"])) for r in cfg.get("redact", [])]
        self.sources: dict[str, SourceSpec] = {}
        for s in cfg.get("sources", []):
            if bool(s.get("url")) == bool(s.get("path")):
                raise AuthoringError(fixed(f"source {s.get('id')!r}: give either a path or a url", "give the source exactly one of `path:` or `url:` in the workspace file"))
            path = s.get("path") or f"{SNAPSHOTS}/{s['id']}"
            spec = SourceSpec(s["id"], s.get("kind", "records"), path, tuple(s.get("globs", [])),
                              bool(s.get("local_only", False)), tuple(s.get("exclude", [])), s.get("url"))
            self.sources[spec.id] = spec
        self._chunks: dict[str, list[Chunk]] = {}

    # -- sources ---------------------------------------------------------------------------
    def chunks(self, source_id: str) -> list[Chunk]:
        spec = self.sources.get(source_id)
        if spec is None:
            raise AuthoringError(fixed(f"no source {source_id!r}", "use a source id listed in the workspace file's `sources:`, or add the source there with a `path:` or `url:`"))
        if spec.kind == "interview-log" or source_id not in self._chunks:
            self._chunks[source_id] = read(spec, self.root, self.extra, self.exclude)
        return self._chunks[source_id]

    def stale_sources(self) -> list[str]:
        """Sources that no longer point at a file (a removed path, a glob matching nothing)."""
        return [m for s in self.sources.values() for m in stale(s, self.root, self.exclude)]

    def list_sources(self) -> list[dict[str, Any]]:
        out = []
        for s in self.sources.values():
            row = {"id": s.id, "kind": s.kind, "path": s.path, "local_only": s.local_only,
                   "chunks": len(self.chunks(s.id))}
            if s.url:
                meta = self.root / s.path / "snapshot.json"
                row.update(url=s.url, fetched=json.loads(meta.read_text()) if meta.exists() else None)
            out.append(row)
        return out

    def fetch(self, source_id: str | None = None) -> list[dict[str, Any]]:
        """Fetch link sources into their snapshots (all, or one). Re-fetching replaces the
        snapshot; refs into it may change, so fetch before drafting from it."""
        if source_id and source_id not in self.sources:
            raise AuthoringError(fixed(f"no source {source_id!r}", "use a source id listed in the workspace file's `sources:`, or add the source there with a `path:` or `url:`"))
        targets = [self.sources[source_id]] if source_id else [s for s in self.sources.values() if s.url]
        out = []
        for spec in targets:
            if not spec.url:
                raise AuthoringError(fixed(f"source {spec.id!r} is a path, not a link", "fetch only a source with a `url:`; a `path:` source is read in place"))
            try:
                out.append({"id": spec.id, **fetch(spec, self.root)})
            except FetchError as e:
                raise AuthoringError(str(e)) from None
            self._chunks.pop(spec.id, None)
        return out

    def read_source(self, source_id: str, offset: int = 0, limit: int = 20) -> dict[str, Any]:
        spec = self.sources.get(source_id)
        if spec is None:
            raise AuthoringError(fixed(f"no source {source_id!r}", "use a source id listed in the workspace file's `sources:`, or add the source there with a `path:` or `url:`"))
        if spec.local_only:
            raise AuthoringError(fixed(f"source {source_id!r} is local-only: its content is never sent to a model", "read it yourself, or remove `local_only: true` from the source if its content may be shared"))
        cs = self.chunks(source_id)[offset:offset + limit]
        self._used(source_id, [c.ref for c in cs])
        return {"source": source_id, "offset": offset, "total": len(self.chunks(source_id)),
                "chunks": [{"ref": c.ref, "text": c.text, "redactions": c.redactions} for c in cs]}

    def search_sources(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        q = query.lower()
        hits = []
        for spec in self.sources.values():
            if spec.local_only:
                continue
            for c in self.chunks(spec.id):
                i = c.text.lower().find(q)
                if i >= 0:
                    hits.append({"ref": c.ref, "snippet": c.text[max(0, i - 120):i + 240]})
                    if len(hits) >= limit:
                        break
            if len(hits) >= limit:
                break
        for sid in {h["ref"].split(":", 1)[0] for h in hits}:
            self._used(sid, [h["ref"] for h in hits if h["ref"].startswith(sid + ":")])
        return hits

    def _used(self, source_id: str, refs: list[str]) -> None:
        self._append(self.usage_path, {"at": _now(), "source": source_id, "refs": refs})

    def resolve_ref(self, ref: str) -> tuple[str, str | None]:
        """A citation as written: an exact chunk ref, or words from the passage (ADR-0049, B4).
        Words resolve to the one chunk that contains them (case and spacing ignored), within the
        source named before a colon if there is one. Returns (ref, the quote, if words were given)."""
        sid, _, rest = ref.partition(":")
        if sid in self.sources and any(c.ref == ref for c in self.chunks(sid)):
            return ref, None
        if len(ref.split()) < 2:                     # one token: meant as a ref, not as words
            if sid not in self.sources or not rest:
                raise AuthoringError(fixed(f"unknown source in ref {ref!r}",
                                           "cite a ref of the form `<source>:<chunk>`, as `search` returns "
                                           "it, or quote words from the passage"))
            raise AuthoringError(fixed(f"no chunk {ref!r}", "run `search` with words from the passage, and "
                                       "cite the `ref` it returns, or quote the words"))
        if sid in self.sources and rest.strip():
            specs, words = [self.sources[sid]], rest
        else:
            specs, words = list(self.sources.values()), ref
        if any(s.local_only for s in specs) and len(specs) == 1:
            # matching would tell a model whether a phrase is in content it may not read (#206's review)
            raise AuthoringError(fixed(f"source {specs[0].id!r} is local-only, so it is not searched for words",
                                       "cite its chunk ref, as the owner gives it"))
        specs = [s for s in specs if not s.local_only]
        words = words.strip().strip('"').strip()
        pattern = _words_pattern(words)
        hits: list[tuple[str, str, str]] = []           # (ref, the passage's own words, source)
        for s in specs:
            for c in self.chunks(s.id):
                # in an interview line only the owner's answer is quoted, never the question asked
                text = (_answer_of(c.text) if s.kind == "interview-log" else c.text) or ""
                if m := pattern.search(text):
                    hits.append((c.ref, m.group(0), s.id))
        if len(hits) > 1:            # the same passage read through several sources: the first declared
            places = {h[0].split(":", 1)[1] for h in hits}
            if len(places) == 1:
                hits = hits[:1]
        if not hits:
            raise AuthoringError(fixed(f"no chunk {ref!r}, and no passage contains those words",
                                       "run `search` with words from the passage, and cite the `ref` it "
                                       "returns or words it shows"))
        if len(hits) > 1:
            shown = ", ".join(h[0] for h in hits[:5]) + (f" and {len(hits) - 5} more" if len(hits) > 5 else "")
            raise AuthoringError(fixed(f"{len(hits)} passages contain {words!r}: {shown}",
                                       "quote more of the passage, or cite one of those refs"))
        ref, said, source = hits[0]
        self._used(source, [ref])
        return ref, " ".join(said.split())             # the passage's own words, not what was typed

    def source_of(self, ref: str, quote: str | None = None) -> dict[str, Any]:
        """Where an element came from: its chunk, and the owner's words if given. A citation by
        quote records the chunk it resolved to, and the quote."""
        ref, quoted = self.resolve_ref(ref)
        spec = self.sources[ref.split(":", 1)[0]]
        out = {"kind": ELEMENT_KIND[spec.kind], "ref": ref}
        if quote or quoted:
            out["quote"] = quote or quoted
        return out

    # -- the draft -------------------------------------------------------------------------
    def draft(self) -> dict[str, Any]:
        if not self.domain_path.exists():
            return {"domain": self.domain_path.name.split(".")[0].replace("-", "_"), "version": 1}
        return load_yaml(self.domain_path.read_text()) or {}

    def _write(self, doc: dict[str, Any]) -> list[dict[str, Any]]:
        """Write the draft only if it parses as a declaration; return the validation issues.
        Once the domain has a commit, its working copy is what the generated tools run, and they
        refuse a declaration with errors. So a change that adds an error is refused there, and
        nothing is written: propose what it refers to first (#124)."""
        try:
            d = Domain.model_validate(doc)
        except ValidationError as e:
            raise AuthoringError(fixed(f"the draft would not parse: {e.errors()[0]['loc']}: {e.errors()[0]['msg']}", "fix the element at that location so the declaration matches the schema (docs/domain-schema.md)")) from None
        issues = validate_domain(d)
        if self.domain_path.exists() and self.commits.log(d.domain):
            before = {(i.code, i.where) for i in validate_domain(Domain.model_validate(self.draft()))
                      if i.severity == "error"}
            new = [i for i in issues if i.severity == "error" and (i.code, i.where) not in before]
            if new:
                raise AuthoringError(
                    fixed(f"{d.domain} is committed, and its tools refuse a declaration with errors; this change "
                    "would add " + "; ".join(f"{i.code} at {i.where}: {i.message}" for i in new) +
                    ". Propose what it refers to first.", "propose the elements it refers to first, then this one"))
        self.domain_path.parent.mkdir(parents=True, exist_ok=True)
        self.domain_path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
        return [{"code": i.code, "where": i.where, "message": i.message, "severity": i.severity}
                for i in issues]

    def _with_provenance(self, segs: list[str], value: Any, source: dict[str, Any]) -> Any:
        if segs[0] != "glossary":
            value = _demote(copy.deepcopy(value))
        if value is None or not is_element(segs):
            return value
        if isinstance(value, str) and segs[0] == "transitions":
            if value in ("n/a", UNDECIDED):
                return value            # a bare cell carries no provenance in schema v1
            value = {"to": value}
        if not isinstance(value, dict):
            raise AuthoringError(fixed(f"{'.'.join(segs)} must be an object", "give the value as a mapping"))
        return {**value, "source": source, "status": "proposed"}

    def propose(self, path: str, value: Any, source_ref: str, quote: str | None = None) -> dict[str, Any]:
        segs = element_path(path)
        _no_provenance_path(segs)
        src = self.source_of(source_ref, quote)
        doc = self.draft()
        _set(doc, segs, self._with_provenance(segs, value, src))
        _demote_enclosing(doc, segs, src)
        issues = self._write(doc)
        marked = is_element(segs) or any(is_element(segs[:k]) for k in range(2, len(segs)))
        if not marked:
            # Fixtures and the glossary carry no provenance: the change is logged, so the person
            # sees it with what is to confirm, and it shows in the commit's review diff.
            self._append(self.log_path, {"at": _now(), "kind": "unmarked-proposal", "path": path,
                                         "source": src.get("ref")})
        return {"path": path, "status": "proposed", "marked": marked, "issues": issues}

    def choice(self, choice_id: str) -> tuple[Question, Choice]:
        """A choice by its id (`<question id>/<n>`), from the questions of every stage."""
        from .stages import STAGES
        plan = self._plan()
        if plan.d is not None:
            for st in STAGES:
                for q in plan.bundle(st):
                    for c in q.choices:
                        if c.id == choice_id:
                            return q, c
        raise AuthoringError(fixed(f"no choice {choice_id!r} among the open questions: the question was "
                                   "answered, or its choices changed since they were shown",
                                   "ask `next_questions` again, show the owner the choices now offered, and "
                                   "answer with one of those ids"))

    def answer(self, question_id: str, answer: str, decisions: list[dict[str, Any]] | str,
               question: str | None = None) -> dict[str, Any]:
        """Record the owner's answer (their words) and apply its decisions as proposed
        elements citing the answer. Confirmation is a separate, human-only step. `decisions` may
        be `"choice:<id>"`: the decisions of a choice the question offered (B1); a choice that
        skips a stage skips it, with the owner's words as the reason."""
        if not answer.strip():
            raise AuthoringError(fixed("an answer quotes the owner's words", "pass the owner's answer, in their words, as the answer text"))
        stage_now = self._current_stage()            # before the answer moves the interview on
        chosen: Choice | None = None
        if isinstance(decisions, str):
            if not decisions.startswith("choice:"):
                raise AuthoringError(fixed(f"decisions {decisions[:40]!r} are neither a list nor a choice",
                                           "pass a list of {path, value}, or `choice:<id>`"))
            q, c = self.choice(decisions[len("choice:"):])
            question = question or q.text
            if c.skip:
                self.skip_stage(c.skip, answer)
                stage_now = c.skip
            decisions, chosen = c.decisions, c
        else:
            q = self._find_question(question_id)
        text = question or self._all_questions().get(question_id)
        if text is None:
            raise AuthoringError(fixed(f"unknown question {question_id!r}: pass its text", "pass the question's text with the answer, or use an id `next_questions` returned"))
        doc = self.draft()
        examples: list[Any] = []                     # kept in the log: an example has no provenance
        named: dict[str, Any] = {}                   # actions whose actor is still to be chosen
        n = self._lines(self.log_path) + 1
        ref = f"{self._log_source_id()}:{self.log_path.relative_to(self.root).as_posix()}#L{n}"
        for dec in decisions:
            segs = element_path(dec["path"])
            value = dec.get("value")
            if (len(segs) == 2 and segs[0] == "actions" and isinstance(value, dict) and "actor" not in value
                    and _get(doc, segs) is None):
                _check_named(segs[1], value, doc)    # named in the owner's words; its actor is a choice (ADR-0053)
                named[segs[1]] = value
                continue
            if segs == ["world", "fixtures"]:
                _add_fixture(doc, dec.get("value"))      # one real example joins the others (B2)
                examples.append(dec.get("value"))
                continue
            _no_provenance_path(segs)
            src = {"kind": "interview", "ref": ref, "quote": answer}
            _set(doc, segs, self._with_provenance(segs, dec.get("value"), src))
            _demote_enclosing(doc, segs, src)
        applied = [d["path"] for d in decisions if d["path"] not in {f"actions.{k}" for k in named}]
        issues = self._write(doc) if applied else []
        stage = question_id.split(":")[1] if question_id.startswith("bundle:") else stage_now
        offered = q is not None and any(c.recommended for c in q.choices)
        self._append(self.log_path, {"at": _now(), "kind": "answer", "stage": stage, "question_id": question_id,
                                     "question": text, "answer": answer, "decisions": applied,
                                     # what ADR-0053's choice target counts (`interview_share`)
                                     "offered": offered, "choice": chosen.id if chosen else None,
                                     "qkind": q.kind if q is not None else None,
                                     "recommended": bool(chosen and chosen.recommended),
                                     **({"asked": f"{q.kind}:{q.subject}"} if q is not None and q.subject else {}),
                                     **({"named": named} if named else {}),
                                     **({"examples": examples} if examples else {})})
        return {"ref": ref, "applied": applied, "issues": issues, "named": sorted(named),
                "map": self.live_map()["text"]}

    def note_attempt(self, kind: str, q: Question, error: str = "") -> None:
        """An answer the interview refused, or a question left when the person stopped: logged so the
        choice measure counts it (`interview_share`). The typed words are not kept as an answer."""
        self._append(self.log_path, {"at": _now(), "kind": kind, "question_id": q.id, "qkind": q.kind,
                                     "offered": any(c.recommended for c in q.choices),
                                     **({"error": error} if error else {})})

    def limit_answer(self, q: Question, text: str) -> list[dict[str, Any]]:
        """A limit as the person states it at a limit question: `over 1,000`, `over 1,000, only finance`,
        `amount over 1000 only finance`. Only the facts the question is about, and declared roles."""
        from .ruling import number
        plan = self._plan({})
        d = plan.d
        action, _, prop = q.subject.partition(".")
        m = re.fullmatch(r"(?:(?P<fact>[A-Za-z_ ]+?)\s+)?(?:over|above|more than)\s+(?P<n>\d[\d.,]*\d|\d)"
                         r"(?:\s*,?\s*only\s+(?:the\s+|a\s+|an\s+)?(?P<role>[A-Za-z_ -]+?))?\s*\.?", text.strip(),
                         re.IGNORECASE)
        if not m or d is None or action not in d.actions:
            raise AuthoringError(fixed(f"{text!r} is not a limit", "type `over N`, or `over N, only ROLE`; or a choice's number"))
        props = [prop] if prop else [p for p, s_ in d.objects[d.actions[action].target].properties.items()
                                     if s_.type in ("number", "integer")]
        if m.group("fact"):
            from ..decl.words import normal, term
            want = normal(m.group("fact"))
            props = [p for p in props if want in (normal(p), normal(term(d, p)))]
        if len(props) != 1:
            raise AuthoringError(fixed("which number is limited is not clear", "name the fact first, such as "
                                       f"`{(props or ['amount'])[0]} over 1000`"))
        v = number(m.group("n"))
        if v is None:
            raise AuthoringError(fixed(f"{m.group('n')!r} is not a clear number", "write it as 1000 or 1,000"))
        role = None
        if m.group("role"):
            from ..decl.words import normal
            role = next((r for r in d.roles if normal(r) == normal(m.group("role"))
                         or normal(d.glossary.get(r, "")) == normal(m.group("role"))), None)
            if role is None:
                raise AuthoringError(fixed(f"{m.group('role')!r} is not a role", f"use one of {', '.join(d.roles)}"))
        return plan.limit_decisions(action, props[0], v, role)

    def _find_question(self, question_id: str) -> Question | None:
        from .stages import STAGES
        plan = self._plan({})
        if plan.d is None:
            return None
        for st in STAGES:
            for q in plan.bundle(st):
                if q.id == question_id:
                    return q
        return None

    def _named(self, log: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], dict[str, str]]:
        """Actions the owner named (their words), and the role each was named under, if any."""
        named: dict[str, Any] = {}
        roles: dict[str, str] = {}
        for e in log if log is not None else self._read(self.log_path):
            if e.get("kind") == "answer" and e.get("named"):
                for k, v in e["named"].items():
                    named[k] = v
                    asked = e.get("asked") or ""
                    if asked.startswith("actions:role:"):
                        roles[k] = asked[len("actions:role:"):]
        return named, roles

    def _log_source_id(self) -> str:
        rel = self.log_path.relative_to(self.root).as_posix()
        return next((s.id for s in self.sources.values() if s.kind == "interview-log"
                     and (s.path == rel or rel.startswith(s.path.rstrip("/") + "/"))), "interview")

    def identity(self) -> str | None:
        """Who is at this terminal, named as the git identity adapter names them: `name <email>`
        from the identity file when it lists this repository's git email, else git's
        `user.name <user.email>`, else the login name. Recorded with confirmations and approvals
        made at the terminal, so the log says who decided without anyone typing it."""
        import getpass
        import subprocess

        from ..identity.git import FILE, git_email, load_table
        table = self.root / FILE
        email = git_email(self.root)
        if email and table.exists():
            try:
                listed = load_table(table).get(email)
            except ValueError:
                listed = None
            if listed is not None:
                return listed.actor.id

        def git(key: str) -> str:
            try:
                out = subprocess.run(["git", "-C", str(self.root), "config", key], capture_output=True,
                                     text=True, timeout=5, check=False)
                return out.stdout.strip()
            except (OSError, subprocess.SubprocessError):
                return ""
        name, email = git("user.name"), git("user.email")
        if name:
            return f"{name} <{email}>" if email else name
        try:
            return getpass.getuser() or None
        except Exception:  # noqa: BLE001 - no login name: record nothing rather than guess
            return None

    def confirm(self, paths: list[str], via: str, who: str | None = None) -> dict[str, Any]:
        """Mark elements confirmed. Only a person confirms: through a declared action the kernel
        checked was taken by that person (`kernel`, naming them), or at their own terminal
        (`terminal`, where `who` defaults to the terminal's identity)."""
        if via not in CHANNELS:
            raise AuthoringError(fixed("only a person confirms: at their own terminal, or through a declared action the "
                                 "kernel checked was taken by that person", "ask the person to run the confirm action themselves, at their terminal or through a human request"))
        if via == "kernel" and not who:
            raise AuthoringError(fixed("a confirmation through the kernel names the person who took it", "pass the person who confirmed, as the kernel recorded them"))
        if who is None and via == "terminal":
            who = self.identity()
        doc = self.draft()
        for p in paths:
            segs = element_path(p)
            el = _get(doc, segs)
            if not is_element(segs) or not isinstance(el, dict) or "source" not in el:
                raise AuthoringError(fixed(f"{p} is not a drafted element with a source", "confirm only elements that were proposed with a source; `next_questions` lists them"))
            el["status"] = "confirmed"
            for part in (el.get("by_role") or {}).values():   # a cell's per-role parts are one element
                if isinstance(part, dict) and part.get("status") == "proposed":
                    part["status"] = "confirmed"
        issues = self._write(doc)
        self._append(self.log_path, {"at": _now(), "kind": "confirm", "paths": paths, "via": via, "who": who})
        return {"confirmed": paths, "issues": issues}

    # -- one diff to confirm (ADR-0049, B5) ---------------------------------------------------
    def review(self) -> list[dict[str, Any]]:
        """Every element still proposed in the working copy: what it says now, what the domain's
        approved `main` says there (None: new), and where it came from. A person confirms from this
        one view instead of reading the draft element by element."""
        doc = self.draft()
        before: dict[str, Any] = {}
        d = doc.get("domain")
        main = self.commits.main(d) if isinstance(d, str) and d and self.commits.log(d) else None
        if main is not None:
            before = self.commits.declaration(d, main.id)
        out = []
        for path in self._proposed(doc):
            segs = element_path(path)
            el = _get(doc, segs)
            old = _get(before, segs) if before else None
            out.append({"path": path, "now": _bare(el), "before": _bare(old) if old is not None else None,
                        "source": (el or {}).get("source") if isinstance(el, dict) else None,
                        "main": main.id if main else None})
        return out

    def live_map(self, d: Domain | None = None, mermaid: bool = False) -> dict[str, Any]:
        """The draft as a map while the owner answers (ADR-0049, B3): per thing with stages, every
        stage and every action on it, saying where the action leads (`-> X`), that it is refused
        (`x`), does not apply (`-`), is still open (`?`, also for a cell or a stage row the draft
        lacks, which is refused until decided) or only proposed (`*`); a per-role cell shows each
        role. `n/a` carries no provenance in schema v1, so it never shows `*`. With `mermaid`, also
        the world map's state diagrams. `d` is the parsed draft when the caller has it."""
        if d is None:
            try:
                d = Domain.model_validate(self.draft())
            except ValidationError:
                return {"text": "", "mermaid": {}}

        def show(c: Any) -> str:
            mark = "*" if getattr(c, "status", None) == "proposed" else ""
            if isinstance(c, str):
                return "?" if c == UNDECIDED else "-" if c == "n/a" else f"-> {c}"
            if hasattr(c, "by_role"):
                return "by role: " + "; ".join(f"{r} {show(v)}" for r, v in c.by_role.items()) + \
                    " (other roles -)" + mark
            if hasattr(c, "deny"):
                return "x" + mark
            return f"-> {getattr(c, 'to', '?')}{mark}"

        lines = []
        for obj, tr in d.transitions.items():
            acts = [n for n, a in d.actions.items() if a.target == obj and a.creates is None]
            prop = d.objects[obj].properties.get(tr.field) if obj in d.objects else None
            states = list(tr.matrix) + [s for s in (getattr(prop, "enum", None) or []) if s not in tr.matrix]
            lines.append(f"{obj} ({tr.field}; starts {tr.initial or '?'})")
            for state in states:
                row = tr.matrix.get(state) or {}
                lines.append(f"  {state}: " + ", ".join(f"{n} {show(row.get(n, UNDECIDED))}" for n in acts))
        if lines:
            lines.append("(-> leads to, x refused, - does not apply, ? still open and refused until decided, "
                         "* proposed, not yet confirmed)")
        lines += self._cast_map(d)
        out: dict[str, Any] = {"text": "\n".join(lines), "mermaid": {}}
        if mermaid:
            from ..worldmap import build_world_map, to_mermaid
            out["mermaid"] = to_mermaid(build_world_map(d)).get("states", {})
        return out

    def _cast_map(self, d: Domain) -> list[str]:
        """Roles → things → actions, from the cast stage on (ADR-0053; review of 2026-11-10): who
        does what to which thing, before there is any stage to draw. An action named but whose
        actor is still open shows under `?`."""
        if not (d.roles or d.objects):
            return []
        named, _ = self._named()

        def mark(x: Any) -> str:
            return "*" if getattr(getattr(x, "status", None), "value", getattr(x, "status", None)) == "proposed" else ""
        out = ["Who does what" + (" (* proposed, not yet confirmed)" if self._proposed(self.draft()) else "") + ":"]
        out.append("  roles: " + (", ".join(d.roles) or "(none yet)"))
        for obj, o in d.objects.items():
            facts = ", ".join(o.properties) or "no facts yet"
            out.append(f"  {obj}{mark(o)}: {facts}")
        for r in d.roles:
            acts = [f"{n}{mark(a)} -> " + (f"new {a.creates}" if a.creates else str(a.target)) +
                    (" (a person only)" if a.requires == "human" else "")
                    for n, a in d.actions.items()
                    if any((x if isinstance(x, str) else x.role) == r for x in a.actor)]
            out.append(f"  {r}: " + ("; ".join(acts) if acts else "nothing yet"))
        pending = {n: v for n, v in named.items() if n not in d.actions}
        if pending:
            out.append("  ? (who may, still open): " + "; ".join(
                f"{n} -> " + (f"new {v.get('creates')}" if v.get("creates") else str(v.get("target"))) for n, v in pending.items()))
        return out

    def decisions(self) -> list[dict[str, str]]:
        """What confirming and approving the draft decides, in the domain's words (ADR-0049, D2).
        Against the approved `main`, since approving merges into it: a branch's own earlier,
        unapproved commits are part of what this approval decides. Empty when the draft does not
        parse."""
        from ..check.decisions import decisions
        doc = self.draft()
        try:
            new = Domain.model_validate(doc)
        except ValidationError:
            return []
        d = doc.get("domain")
        main = self.commits.main(d) if isinstance(d, str) and d and self.commits.log(d) else None
        return decisions(new, self.commits.domain(d, main.id) if main else None)

    def _unenforced(self) -> int:
        from ..check.decisions import unenforced
        doc = self.draft()
        try:
            new = Domain.model_validate(doc)
        except ValidationError:
            return 0
        d = doc.get("domain")
        main = self.commits.main(d) if isinstance(d, str) and d and self.commits.log(d) else None
        return unenforced(new, self.commits.domain(d, main.id) if main else None)

    def render_review(self) -> str:
        items = self.review()
        if not items:
            return "Nothing is proposed: there is nothing to confirm.\n"
        lines = [f"{len(items)} proposed element(s), against main "
                 f"{items[0]['main'] or '(none yet: every element is new)'}:", ""]
        for it in items:
            src = it["source"] or {}
            lines.append(f"{'~' if it['before'] is not None else '+'} {it['path']}"
                         f"    (from {src.get('ref', '?')})")
            if src.get("quote"):
                lines.append(f'    "{src["quote"]}"')
            if it["before"] is not None:
                for ln in _show(it["before"]).rstrip().splitlines():
                    lines.append(f"    - {ln}")
            for ln in _show(it["now"]).rstrip().splitlines():
                lines.append(f"    + {ln}")
            lines.append("")
        from ..check.decisions import render
        return "\n".join(lines) + "\n" + render(self.decisions(), self._unenforced())

    # -- interview questions (ADR-0014) ----------------------------------------------------
    def attempts_by_action(self) -> dict[str, int]:
        """Attempts that hit an undecided cell, per action, from the configured event store
        (`event_store` in the workspace config). M0a attributes them to the action, because
        attempt events do not record the state they were made in."""
        if not self.event_store:
            return {}
        from ..store import open_store
        try:
            store = open_store(self.event_store)
        except ValueError as e:
            raise AuthoringError(fixed(f"event_store: {e}", "set `event_store:` in the workspace file to `sqlite:FILE`, `jsonl:DIR` or `memory`")) from None
        out: dict[str, int] = {}
        for stream in store.streams():
            for e in store.read_attempts(stream):
                if e.payload.get("code") == UNDECIDED:
                    out[e.payload["action"]] = out.get(e.payload["action"], 0) + 1
        return out

    def _plan(self, attempts: dict[str, int] | None = None):
        from .stages import Plan
        doc = self.draft()
        try:
            d = Domain.model_validate(doc)
            issues = validate_domain(d)
        except ValidationError:
            d, issues = None, []
        return Plan(self, doc, d, issues, attempts if attempts is not None else self.attempts_by_action())

    def questions(self, limit: int = 10, attempts: dict[str, int] | None = None,
                  stage: str | None = None) -> dict[str, Any]:
        """The bundle of questions for the current stage (or `stage`), with progress (ADR-0025).
        Answer the whole bundle at once with `answer(bundle_id, ...)`."""
        from .stages import BY_NAME
        plan = self._plan(attempts)
        if plan.d is None:   # _plan found the draft does not parse; say why
            try:
                Domain.model_validate(plan.doc)
            except ValidationError as e:
                why = f"the draft does not parse: {e.errors()[0]['msg']}"
            return {"stage": None, "questions": [], "progress": [], "stop": {"stop": False, "why": why}, "map": ""}
        if stage is not None and stage not in BY_NAME:
            raise AuthoringError(fixed(f"unknown stage {stage!r}: one of {list(BY_NAME)}", "use one of the stages listed"))
        st = BY_NAME[stage] if stage else plan.current()
        if st is None:
            return {"stage": None, "goal": "Every stage is done.", "questions": [], "total": 0,
                    "map": self.live_map(plan.d)["text"],
                    "progress": plan.progress(), "stop": self._stop(plan.d, plan.attempts)}
        qs = plan.bundle(st)
        return {"stage": st.name, "title": st.title, "goal": st.goal, "optional": st.optional,
                "map": self.live_map(plan.d)["text"],
                "bundle_id": self._bundle_id(st.name, qs),
                "questions": [x.as_dict() for x in qs[:limit]], "total": len(qs),
                "progress": plan.progress(), "stop": self._stop(plan.d, plan.attempts)}

    def current_bundle(self) -> tuple[Any, list[Question]]:
        """The current stage and its questions as objects (for a front end such as
        `toprope-interview`); (None, []) when every stage is done or the draft does not parse."""
        plan = self._plan()
        st = plan.current() if plan.d is not None else None
        return st, (plan.bundle(st) if st is not None else [])

    @staticmethod
    def _bundle_id(stage: str, qs) -> str:
        return f"bundle:{stage}:" + hashlib.sha1("|".join(q.id for q in qs).encode()).hexdigest()[:8]

    def _all_questions(self) -> dict[str, str]:
        """Every question of every stage, and each stage's bundle, by id → text."""
        from .stages import STAGES
        plan = self._plan()
        out: dict[str, str] = {}
        if plan.d is None:
            return out
        for st in STAGES:
            qs = plan.bundle(st)
            for q in qs:
                out[q.id] = q.text
            out[self._bundle_id(st.name, qs)] = f"[{st.title}] " + " / ".join(q.text for q in qs)
        return out

    def _current_stage(self) -> str | None:
        plan = self._plan({})
        cur = plan.current() if plan.d is not None else None
        return cur.name if cur else None

    def progress(self) -> dict[str, Any]:
        plan = self._plan()
        cur = plan.current() if plan.d is not None else None
        return {"current": cur.name if cur else None, "stages": plan.progress(),
                "proposed": len(self._proposed(plan.doc))}

    def skip_stage(self, stage: str, reason: str) -> dict[str, Any]:
        """The owner says an optional stage has nothing (e.g. no invariants, no handoffs).
        Recorded in their words in the interview log."""
        from .stages import BY_NAME
        st = BY_NAME.get(stage)
        if st is None or not st.optional:
            raise AuthoringError(fixed(f"only optional stages can be skipped: "
                                 f"{[s for s, x in BY_NAME.items() if x.optional]}", "skip only an optional stage listed; answer the others"))
        if not reason.strip():
            raise AuthoringError(fixed("a skip quotes the owner's reason", "pass the owner's reason for skipping, in their words"))
        self._append(self.log_path, {"at": _now(), "kind": "skip", "stage": stage, "reason": reason})
        return self.progress()

    def _cell_questions(self, d: Domain, attempts: dict[str, int]) -> list[Question]:
        """ADR-0014 within the transitions stage: defaults first, then grouped rows, by priority."""
        qs: list[Question] = []

        def q(kind: str, subject: str, text: str, decides: list[str], priority: float,
              choices: list[tuple[str, list[dict[str, Any]], bool, str]] = ()) -> None:
            qid = hashlib.sha1(f"{kind}:{subject}".encode()).hexdigest()[:10]
            qs.append(Question(qid, kind, text, decides, priority,
                               [Choice(choice_id(qid, i, dec), label, dec, rec, why)
                                for i, (label, dec, rec, why) in enumerate(choices, 1)]))

        for obj, tr in d.transitions.items():
            acts = {n: a for n, a in d.actions.items() if a.target == obj and a.creates is None}
            # Defaults first: one question settles an action's whole column.
            for name, a in acts.items():
                undecided = [s for s in tr.matrix if tr.matrix[s].get(name, UNDECIDED) == UNDECIDED]
                if len(undecided) >= 2 and a.applies_in is None:
                    allowed = sorted(s for s in tr.matrix if _target(tr.matrix[s].get(name)) is not None)
                    paths = [f"transitions.{obj}.matrix.{s}.{name}" for s in undecided]
                    verb = a.description.rstrip(".").lower()
                    deny = [{"path": p_, "value": {"deny": f"Not while {_a(obj)} is {s}."}} for p_, s in zip(paths, undecided)]
                    na = [{"path": p_, "value": "n/a"} for p_ in paths]
                    moves = _moves(d, obj, tr, name, a, undecided)
                    choices = [(label, [{"path": f"transitions.{obj}.matrix.{s}.{name}",
                                         "value": to if s == frm else {"deny": f"Not while {_a(obj)} is {s}."}}
                                        for s in undecided], rec, why)
                               for label, frm, to, rec, why in moves]
                    choices += [
                        # refusing the whole column is recommended only once the action is allowed somewhere:
                        # for an action that is allowed nowhere, refusing everywhere is never the answer
                        (f"refused in {', '.join(undecided)}, with a reason", deny,
                         bool(allowed) and not any(m[3] for m in moves),
                         "refusing is the safe default (fail-closed), and each refusal is proposed for a "
                         "person to confirm; a reviewed change can open it later"),
                        (f"not applicable in {', '.join(undecided)}"
                         + (f" (it applies only in {', '.join(allowed)})" if allowed else "")
                         + "; n/a cells are not listed for confirmation", na, False, ""),
                    ]
                    q("default", f"{obj}.{name}", f"In which states can someone '{verb}' at all? In every "
                      "other state it is refused, with a reason, or marked not applicable where it makes no sense.",
                      paths, self._priority(undecided, a, attempts.get(name, 0)) + 0.5, choices)
            # Then grouped rows: one question per state with undecided cells.
            for state, cells in tr.matrix.items():
                undecided = [n for n in acts if cells.get(n, UNDECIDED) == UNDECIDED]
                if not undecided:
                    continue
                names = ", ".join(acts[n].description.rstrip(".").lower() for n in undecided)
                paths = [f"transitions.{obj}.matrix.{state}.{n}" for n in undecided]
                recs = [_recommend(tr, state, n, obj) for n in undecided]
                choices = [
                    ("; ".join(f"{n}: {label}" for n, (_, label, _) in zip(undecided, recs)),
                     [{"path": p_, "value": v} for p_, (v, _, _) in zip(paths, recs)], True,
                     "; ".join(f"{n}: {why}" for n, (_, _, why) in zip(undecided, recs))),
                    (f"none of them: each is refused while {_a(obj)} is {state}",
                     [{"path": p_, "value": {"deny": f"Not while {_a(obj)} is {state}."}} for p_ in paths], False, ""),
                    (f"none of them applies to {_a(state)} {obj}", [{"path": p_, "value": "n/a"} for p_ in paths],
                     False, ""),
                ]
                q("row", f"{obj}.{state}", f"Once {_a(obj)} is {state}{_like(d, obj, tr.field, state)}, can anyone "
                  f"still: {names}? If so, who, and what does it become?", paths,
                  max(self._priority([state], acts[n], attempts.get(n, 0)) for n in undecided) + len(undecided),
                  choices)
        return qs

    @staticmethod
    def _priority(cells: list[str], a, attempts: int) -> float:
        risk = 1 if (a.effects or a.records_decision) else 0
        return attempts * 100 + risk * 10 + len(cells)

    def _proposed(self, doc: dict[str, Any]) -> list[str]:
        from ..decl.provenance import proposed_elements
        return proposed_elements(doc)

    def _stop(self, d: Domain, attempts: dict[str, int]) -> dict[str, Any]:
        """ADR-0014 §4: stop when no attempted (or effectful) cell is undecided, or the budget
        is spent. Undecided cells deny by default and stay listed."""
        open_cells = []
        for obj, tr in d.transitions.items():
            for name, a in d.actions.items():
                if a.target != obj or a.creates is not None:
                    continue
                if not (attempts.get(name) or a.effects):
                    continue
                open_cells += [f"{obj}.{s}.{name}" for s in tr.matrix if tr.matrix[s].get(name, UNDECIDED) == UNDECIDED]
        spent = None
        log = self._read(self.log_path)
        if self.budget_minutes and log:
            started = datetime.fromisoformat(log[0]["at"])
            spent = (datetime.now(timezone.utc) - started).total_seconds() / 60 >= self.budget_minutes
        if spent:
            return {"stop": True, "why": "the time budget is spent", "open": open_cells}
        if not open_cells:
            return {"stop": True, "why": "every attempted or effectful cell is decided", "open": []}
        return {"stop": False, "why": f"{len(open_cells)} attempted or effectful cells are undecided", "open": open_cells}

    # -- commits (ADR-0029; bootstrap until the generated Authoring tool takes over) ---------
    @property
    def commits(self):
        from ..commits import CommitStore
        return CommitStore(self.root / ".toprope" / "commits")

    def commit(self, message: str = "", branch: str = "work", merge: str | None = None,
               author: str = "") -> dict[str, Any]:
        """Compile the working copy into an immutable commit on a branch (ADR-0033). Returns what
        to re-confirm: the elements that changed directly since the branch's merge base with
        `main` (`since`; None before the first approval). `merge` names the commit whose
        conflicts this working copy resolves."""
        from ..commits import CommitError
        try:
            c, created = self.commits.commit(self.domain_path, message=message, branch=branch, merge=merge,
                                             author=author)
        except ValidationError as e:
            raise AuthoringError(fixed(f"the draft does not parse: {e.errors()[0]['msg']}", "fix the draft so it matches the schema (docs/domain-schema.md), then commit again")) from None
        except CommitError as e:
            raise AuthoringError(str(e)) from None
        base_id = self.commits.review_base(c.domain, c.id)   # ADR-0033
        review = self.commits.diff(c.domain, base_id, c.id)
        return {"commit": c.id, "seq": c.seq, "branch": branch, "created": created, "interface": c.interface,
                "since": base_id, **review}

    def change_check(self, commit_id: str | None = None, branch: str = "work", since: str | None = None,
                     env: str | Path | None = None, examples: int = 50, cache: bool = True,
                     full: bool = False) -> dict[str, Any]:
        """Run the change check on a commit (default: the branch head) and record it on the
        commit (ADR-0009, ADR-0032). `since` is the base (default: the merge base with `main`);
        `env` a deploy environment, whose event store feeds log replay and the in-flight check.
        The report is also written to `.toprope/checks/<commit>.json`. Unchanged tests come
        from the result cache in `.toprope/cache` (ADR-0013) unless `cache` is False; `full`
        also runs everything uncached and lists selection misses (target 0)."""
        from ..check import check_commit
        from ..commits import CommitError
        d = self.draft().get("domain")
        if not isinstance(d, str) or not d:
            raise AuthoringError(fixed("the draft names no `domain`, so there is no commit log to check", "set `domain:` at the top of the draft"))
        try:
            if commit_id is None:
                refs = self.commits.refs(d)
                if not refs:
                    raise AuthoringError(fixed("nothing to check: commit first", "run `commit_draft` first, then check the commit it makes"))
                if branch not in refs:
                    raise AuthoringError(fixed(f"no branch {branch!r}; branches: {sorted(refs)}", "use one of the branches listed"))
                commit_id = refs[branch]
            base = since if since is not None else "merge-base"
            from ..incremental import ResultCache
            if full and not cache:
                raise AuthoringError(fixed("--full compares with the result cache; it cannot run with --no-cache", "drop `--no-cache`, or drop `--full`"))
            rc = ResultCache(self.root / ".toprope" / "cache") if cache else None
            if env is not None:
                from ..deploy import LocalEnvironment
                if not Path(env).is_dir():
                    raise AuthoringError(fixed(f"no deploy environment at {env}", "pass `--env` the directory of a local deploy environment, or set `env:` in toprope.yaml"))
                with LocalEnvironment(env).events(d) as store:
                    report = check_commit(self.commits, d, commit_id, base, events=store, examples=examples,
                                          cache=rc, full=full)
            else:
                report = check_commit(self.commits, d, commit_id, base, examples=examples, cache=rc, full=full)
        except CommitError as e:
            raise AuthoringError(str(e)) from None
        out = {"commit": commit_id, **report.to_json()}
        path = self.root / ".toprope" / "checks" / f"{commit_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return out

    def checkout(self, commit_id: str, force: bool = False) -> dict[str, Any]:
        """Load a commit into the working copy (ADR-0032); committing it is a revert or a restart.
        Refused when the working copy has changes no commit holds, unless `force`."""
        from ..commits import CommitError
        try:
            d = self.draft().get("domain")
        except Exception as e:                       # noqa: BLE001 - an unreadable draft
            if not force:
                raise AuthoringError(fixed(f"cannot read the working copy: {e}", "fix the declaration file so it parses, or restore it with `git checkout -- <file>`, then check out again")) from None
            d = next((x.name for x in sorted(self.commits.root.glob("*")) if x.is_dir()
                      and any(c.id == commit_id for c in self.commits.log(x.name))), None)
        if not isinstance(d, str) or not d:
            raise AuthoringError(fixed("the draft names no `domain`, so there is no commit log to check out from", "set `domain:` at the top of the draft"))
        try:
            c = self.commits.checkout(d, commit_id, self.domain_path, force=force)
        except CommitError as e:
            raise AuthoringError(str(e)) from None
        return {"commit": c.id, "content": c.content}

    def element_log(self, key: str, at: str | None = None) -> list[dict[str, Any]]:
        """An element's history (ADR-0032): the commits that changed it, with what it cites."""
        from ..commits import CommitError
        d = self.draft().get("domain")
        if not isinstance(d, str) or not d:
            raise AuthoringError(fixed("the draft names no `domain`, so there is no commit log", "set `domain:` at the top of the draft"))
        try:
            return self.commits.element_log(d, key, at)
        except CommitError as e:
            raise AuthoringError(str(e)) from None

    def merge_main(self, branch: str = "work") -> dict[str, Any]:
        """Bring `main` into a branch's working copy (ADR-0033). Writes the semantic 3-way merge
        into the working copy and lists the conflicts for the person to resolve: at a path
        conflict the branch's value is kept; at an element conflict the element holds both
        sides' changes, field by field, for the person to judge. Then `commit(merge=<main>)` records both parents.
        Refuses when the working copy has changes not yet committed to the branch."""
        d = self.draft().get("domain")
        if not isinstance(d, str) or not d:
            raise AuthoringError(fixed("the draft names no `domain`, so there is no commit log to merge in", "set `domain:` at the top of the draft"))
        from ..commits import CommitError
        try:
            return self.commits.merge_main(d, self.domain_path, branch, self.draft().get("version", 1))
        except CommitError as e:
            raise AuthoringError(str(e)) from None

    def approve_commit(self, commit_id: str, via: str, who: str) -> dict[str, Any]:
        """Approve a commit: merge it into `main` and tag the result (ADR-0033). Only a person,
        through a human channel (as `confirm`). Conflicts are an error that lists them; bring
        `main` into the branch with `merge_main`, resolve, commit, and approve again."""
        if via not in CHANNELS:
            raise AuthoringError(fixed("only a person approves: at their own terminal, or through a declared action", "ask the person to run `approve_commit` themselves, at their terminal or through a human request"))
        d = self.draft().get("domain")
        if not isinstance(d, str) or not d:
            raise AuthoringError(fixed("the draft names no `domain`, so there is no commit log to approve in", "set `domain:` at the top of the draft"))
        from ..commits import CommitError
        try:
            target = self.commits.approve(d, commit_id, who)
        except CommitError as e:
            raise AuthoringError(str(e)) from None
        main = self.commits.main(d)
        self._append(self.log_path, {"at": _now(), "kind": "approve", "commit": commit_id, "main": main.id if main else None,
                                     "via": via, "who": who})
        return {"commit": commit_id, "approved": True, "new": target is not None, "main": main.id if main else None}

    # -- logs ------------------------------------------------------------------------------
    def _append(self, path: Path, entry: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    @staticmethod
    def _lines(path: Path) -> int:
        return sum(1 for _ in path.open()) if path.exists() else 0

    @staticmethod
    def _read(path: Path) -> list[dict[str, Any]]:
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []

    def check(self, levels: tuple[str, ...] = ("model",), examples: int = 50) -> dict[str, Any]:
        """Validate the draft, run the harness on it, and summarize the world map."""
        doc = self.draft()
        try:
            d = Domain.model_validate(doc)
        except ValidationError as e:
            return {"parses": False, "error": str(e.errors()[0])}
        issues = validate_domain(d)
        out: dict[str, Any] = {"parses": True, "issues": [{"code": i.code, "where": i.where, "message": i.message,
                                                           "severity": i.severity} for i in issues]}
        if any(i.severity == "error" for i in issues):
            return out
        from ..harness import run_harness
        from ..worldmap import build_world_map
        r = run_harness(d, levels=levels, explore_examples=examples, races=False)
        wm = build_world_map(d, r.to_json())
        edges = wm["behavior"]["edges"]
        out["harness"] = {"ok": r.ok, "summary": r.summary()}
        out["matrix"] = {"cells": len(edges), "undecided": sum(e["fog"] for e in edges),
                         "proposed": len(self._proposed(doc))}
        return out


__all__ = ["CONFIG", "AuthoringError", "Question", "Workspace"]
