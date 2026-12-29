"""Rule steps: validate, import, pair, store, resolve, archive, report. Standard library only. No model calls."""
import hashlib, json, math, os, re, shutil
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

LABELS = ("conflicting", "changed", "different_scope", "compatible")
BASES = ("stated", "file", "unknown")
OPEN_LABELS = ("conflicting", "changed")  # these need a decision
ACTIONS = ("keep_a", "keep_b", "both", "rewrite", "not_conflict")
FIELDS = {"id", "subject", "claim", "date", "source", "scope", "quote", "date_basis"}
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ISO = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")

# Keyword guard. It catches plain wording, not every paraphrase; see README limits.
SENSITIVE = re.compile(r"\b(diagnos\w*|medicat\w*|therap(?:y|ist)|depress\w*|anxiety|adhd|autis\w*|bipolar|pregnan\w*|disab(?:led|ility)|"
    r"cancer|hiv|allerg\w*|religio\w*|church|christian|muslim|jewish|hindu|atheis\w*|republican|democrat|politic\w*|voted?|"
    r"sexual\w*|gay|lesbian|transgender|ethnic\w*|race|immigra\w*|visa status|citizenship|union member\w*|salary|net worth|"
    r"account balance|credit score|suicid\w*|self-harm|arrest\w*|abuse\w*)\b", re.I)
PERSONALITY = re.compile(r"\b(personality|narciss\w*|hypocri\w*|dishonest|liar|lying|insecure|unstable|impulsive|neurotic|"
    r"character flaw|indecisive person|psycholog\w*|deep down|subconscious\w*)\b", re.I)

STOP = set("""a an the and or but if so to of in on at by for from with as is are was were be been being it its this that these those he his him she her they
their them we our you your i my me not no than then there here when where which who what how why all any each every some more most other into out up down over about
wants want wanted likes like prefers prefer going goes go says said asked ask plans plan use uses used using make makes made get gets rather also just only per via vs
will would can could should may might has have had do does did done new one two keep keeps kept claude stated item items thing things because while until after before""".split())
CUES = [("free","pay"),("free","paid"),("local","cloud"),("local","hosted"),("fewest","many"),("one","multiple"),("deepen","widen"),
        ("spread","widen"),("automated","hands-on"),("automate","manual"),("sell","hold"),("sell","keep"),("never","always"),("drop","keep"),
        ("private","public"),("minimal","more"),("less","more"),("generic","unique"),("baseline","unique"),("finish","as-is"),("daily","never"),
        ("hold","off"),("avoid","want"),("replace","alongside"),("spreading","beyond")]
NEG = re.compile(r"\b(not|never|no|without|don't|doesn't|won't|avoid\w*|declin\w*|dropp\w*|instead|rather than|stop\w*)\b", re.I)


class BeliefError(ValueError):
    """Bad input. The message says how to fix it."""


def _date(v):
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        raise BeliefError(f"date must be YYYY-MM-DD or null, got {v!r}")


def validate_claim(c):
    if not isinstance(c, dict):
        raise BeliefError("each claim must be a JSON object")
    missing = [k for k in ("id", "subject", "claim", "date", "source") if k not in c]
    if missing:
        raise BeliefError(f"missing field(s): {', '.join(missing)}")
    extra = set(c) - FIELDS
    if extra:
        raise BeliefError(f"unknown field(s): {', '.join(sorted(extra))}")
    for k in ("id", "subject", "claim", "source"):
        if not isinstance(c[k], str) or not c[k].strip():
            raise BeliefError(f"{k} must be non-empty text")
    for k in ("scope", "quote"):
        if c.get(k) is not None and not isinstance(c[k], str):
            raise BeliefError(f"{k} must be text")
    if not SLUG.match(c["subject"]):
        raise BeliefError("subject must be a slug such as 'sam' (a-z, 0-9, - or _)")
    if len(c["claim"]) > 2000:
        raise BeliefError("claim is over 2,000 characters; split it into single statements")
    if c["date"] is not None:
        _date(c["date"])
    basis = c.get("date_basis") or ("stated" if c["date"] else "unknown")
    if basis not in BASES or (basis == "unknown") != (c["date"] is None):
        raise BeliefError("date_basis must be stated or file with a date, or unknown with a null date")
    return {**c, "date_basis": basis}


def parse_jsonl(text):
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise BeliefError(f"line {n} is not valid JSON: {e.msg}")
    return out


def parse_memory_markdown(text, subject, source, updated=None):
    """'- [stated] ...' lines -> claims. Other lines are skipped: only what the person said counts."""
    claims, seen = [], set()
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]\s+\[stated\]\s+(.*\S)", line)
        if not m:
            continue
        body = re.sub(r"\[\[([^\]]+)\]\]", r"\1", m[1])
        tail = re.search(r"\((20\d\d-\d\d-\d\d)\)\W*$", body)
        inherited = tail[1] if tail else None  # a date in brackets at the end covers the whole line
        for part in re.split(r"(?<=[a-z\d)\"'%])(?<!incl)(?<!e\.g)(?<!i\.e)[.;]\s+(?=[A-Za-z(\"'])", body):
            found = ISO.findall(part)
            inherited = max(found + [inherited or ""]) or None
            if len(part.split()) < 4:
                continue
            i = f"{source}#{hashlib.sha1(part.strip().encode()).hexdigest()[:8]}"  # same words, same id, so a file can be imported again
            if i in seen:
                continue
            seen.add(i)
            d = inherited or updated
            claims.append({"id": i, "subject": subject, "claim": part.strip(), "date": d, "source": source,
                           "date_basis": "stated" if inherited else "file" if updated else "unknown"})
    return claims


def _stem(w):
    for s in ("ing", "ies", "es", "ed", "s"):
        if w.endswith(s) and len(w) - len(s) >= 4:
            return w[: -len(s)]
    return w


def _words(t):
    return re.findall(r"[a-z][a-z\-']+", t.lower())


def _vec(t):
    return Counter(_stem(w) for w in _words(t) if w not in STOP and len(w) > 2)


def cue(a, b):
    wa, wb = set(_words(a)), set(_words(b))
    for x, y in CUES:
        if (x in wa and y in wb and y not in wa) or (y in wa and x in wb and x not in wa):
            return f"{x} / {y}"
    return "negation on one side" if bool(NEG.search(a)) != bool(NEG.search(b)) else None


def candidate_pairs(claims, limit=60, min_score=0.12, per_claim=4):
    """Within one subject: idf-weighted word overlap, raised by an opposing-word cue. Same input, same output."""
    vs = {c["id"]: _vec(c["claim"]) for c in claims}
    df = Counter(w for v in vs.values() for w in v)
    idf = {w: math.log(1 + len(claims) / n) for w, n in df.items()}
    norm = {i: math.sqrt(sum((c * idf[w]) ** 2 for w, c in v.items())) or 1 for i, v in vs.items()}
    post, dots = defaultdict(list), Counter()
    for c in sorted(claims, key=lambda c: c["id"]):
        for w, k in vs[c["id"]].items():
            for other, k2 in post[w]:
                dots[(other, c["id"])] += k * k2 * idf[w] ** 2
            post[w].append((c["id"], k))
    by, rows = {c["id"]: c for c in claims}, []
    for (a, b), d in dots.items():
        s = d / (norm[a] * norm[b])
        q = cue(by[a]["claim"], by[b]["claim"])
        if s < min_score or (s > 0.8 and not q):  # near-identical restatements
            continue
        rows.append((round(s * (1.6 if q and "/" in q else 1.25 if q else 1), 4), a, b, q))
    rows.sort(key=lambda r: (-r[0], r[1], r[2]))
    seen, out = Counter(), []
    for s, a, b, q in rows:
        if seen[a] >= per_claim or seen[b] >= per_claim:
            continue
        seen[a] += 1; seen[b] += 1
        out.append({"pair_id": f"{a}|{b}", "score": s, "cue": q, "origin": "rules"})
        if len(out) >= limit:
            break
    return out


def validate_verdict(v, pairs, claims):
    if not isinstance(v, dict) or set(v) - {"pair_id", "label", "reason", "newer_id"}:
        raise BeliefError("a verdict has only pair_id, label, reason and, for 'changed', newer_id")
    if v.get("pair_id") not in pairs:
        raise BeliefError(f"unknown pair_id {v.get('pair_id')!r}; list or nominate the pair first")
    if v.get("label") not in LABELS:
        raise BeliefError(f"label must be one of {', '.join(LABELS)}")
    r = v.get("reason")
    if not isinstance(r, str) or not 10 <= len(r.strip()) <= 400:
        raise BeliefError("reason must be 10 to 400 characters")
    if SENSITIVE.search(r) or PERSONALITY.search(r):
        raise BeliefError("refused: the reason must compare the two statements, not judge the person or infer a sensitive trait")
    ids = v["pair_id"].split("|")
    if v["label"] == "changed":
        if v.get("newer_id") not in ids:
            raise BeliefError("'changed' needs newer_id: which of the two statements holds now")
        new = claims[v["newer_id"]]; old = claims[ids[0] if v["newer_id"] == ids[1] else ids[1]]
        if not new["date"] or not old["date"]:
            raise BeliefError("'changed' needs a date on both statements; use 'conflicting' when the order is unknown")
        if new["date_basis"] == old["date_basis"] == "stated" and new["date"] < old["date"]:
            raise BeliefError("newer_id points at the older statement")
    elif v.get("newer_id"):
        raise BeliefError("newer_id is only for 'changed'")
    return {k: v[k] for k in ("pair_id", "label", "reason", "newer_id") if v.get(k)}


class Store:
    """One folder per subject: consent.json, claims.jsonl, pairs.jsonl, verdicts.jsonl, resolutions.jsonl (append-only), gone.jsonl."""

    def __init__(self, home=None):
        self.home = Path(home or os.environ.get("BELIEFS_HOME") or Path.home() / ".belief-conflicts")

    def _dir(self, subject):
        if not isinstance(subject, str) or not SLUG.match(subject):
            raise BeliefError("subject must be a slug such as 'sam'")
        return self.home / subject

    def _read(self, subject, name):
        d = self._dir(subject)
        if not (d / "consent.json").exists():
            raise BeliefError(f"no claims for {subject!r}; ingest some first")
        p = d / name
        return parse_jsonl(p.read_text("utf-8")) if p.exists() else []

    def _write(self, subject, name, rows):
        d = self._dir(subject); d.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = d / (name + ".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "utf-8")
        os.chmod(tmp, 0o600); tmp.replace(d / name)

    def ingest(self, subject, claims, is_owner=False, consent=None, sync_source=None):
        d = self._dir(subject)
        if is_owner is not True:
            ok = isinstance(consent, dict) and consent.get("given") is True and str(consent.get("given_by") or "").strip()
            if not ok:
                raise BeliefError("refused: this is not the owner's own data, so consent {given: true, given_by, date} from the person is required")
            _date(consent.get("date"))
        good, dropped = [], 0
        for i, c in enumerate(claims, 1):
            try:
                c = validate_claim(c)
            except BeliefError as e:
                raise BeliefError(f"claim {i}: {e}. Nothing was saved.")
            if c["subject"] != subject:
                raise BeliefError(f"claim {i}: subject {c['subject']!r} is not {subject!r}. Nothing was saved.")
            if "|" in c["id"]:
                raise BeliefError(f"claim {i}: id may not contain '|'. Nothing was saved.")
            if SENSITIVE.search(c["claim"] + " " + (c.get("quote") or "") + " " + (c.get("scope") or "")):
                dropped += 1
            else:
                good.append(c)
        if len({c["id"] for c in good}) != len(good):
            raise BeliefError("duplicate claim ids. Nothing was saved.")
        have = {c["id"]: c for c in (self._read(subject, "claims.jsonl") if (d / "consent.json").exists() else [])}
        gone = 0
        if sync_source is not None:  # this source again: whatever is no longer in it is gone from the notes
            if not claims:
                raise BeliefError("no '- [stated] ...' lines found. Nothing was saved.")
            now, old = {c["id"] for c in good}, {i for i, c in have.items() if c["source"] == sync_source}
            used = {i for p in (self._read(subject, "pairs.jsonl") if have else []) for i in p["pair_id"].split("|")}
            marks = {g["id"]: g for g in (self._read(subject, "gone.jsonl") if have else []) if g["id"] not in now}
            for i in old - now:
                if i in used:
                    marks.setdefault(i, {"id": i, "date": date.today().isoformat()})
                else:
                    del have[i]
            gone = len(old - now)
            have = {i: c for i, c in have.items() if i not in now}
            self._write(subject, "gone.jsonl", marks.values())
        clash = [c["id"] for c in good if c["id"] in have and have[c["id"]] != c]
        if clash:
            raise BeliefError(f"id {clash[0]!r} already exists with different content; use a new id. Nothing was saved.")
        have.update({c["id"]: c for c in good})
        self._write(subject, "claims.jsonl", have.values())
        self._write(subject, "consent.json", [{"owner": is_owner is True, "consent": None if is_owner is True else consent}])
        return {"saved": len(good), "dropped_sensitive": dropped, "gone_from_notes": gone, "total": len(have)}

    def pairs(self, subject, limit=60):
        claims = self._read(subject, "claims.jsonl"); by = {c["id"]: c for c in claims}
        old = {p["pair_id"]: p for p in self._read(subject, "pairs.jsonl")}
        live = [c for c in claims if c["id"] not in self._out(subject)]
        room = max(1, min(int(limit), 500))  # the limit is a budget for the whole subject, so asking twice adds nothing
        if sum(p["origin"] == "rules" for p in old.values()) < room:
            for p in candidate_pairs(live, room):
                old.setdefault(p["pair_id"], p)
        self._write(subject, "pairs.jsonl", old.values())
        done = {v["pair_id"] for v in self._read(subject, "verdicts.jsonl")}
        ok = {c["id"] for c in live}
        waiting = [p for p in old.values() if p["pair_id"] not in done and set(p["pair_id"].split("|")) <= ok]
        todo = waiting[:limit]
        show = lambda i: {k: by[i][k] for k in ("id", "claim", "date", "date_basis", "scope", "source") if by[i].get(k)}
        return {"judged": len(done), "waiting": len(waiting), "pairs": [{**p, "a": show(p["pair_id"].split("|")[0]), "b": show(p["pair_id"].split("|")[1])} for p in todo]}

    def nominate(self, subject, a, b):
        by = {c["id"] for c in self._read(subject, "claims.jsonl")}
        if a not in by or b not in by or a == b:
            raise BeliefError("both ids must be different, existing claims")
        pid = "|".join(sorted((a, b))); rows = self._read(subject, "pairs.jsonl")
        if pid not in {p["pair_id"] for p in rows}:
            rows.append({"pair_id": pid, "score": None, "cue": None, "origin": "nominated"})
            self._write(subject, "pairs.jsonl", rows)
        return {"pair_id": pid}

    def record(self, subject, verdicts):
        claims = {c["id"]: c for c in self._read(subject, "claims.jsonl")}
        pairs = {p["pair_id"] for p in self._read(subject, "pairs.jsonl")}
        have = {v["pair_id"]: v for v in self._read(subject, "verdicts.jsonl")}
        saved, refused = 0, []
        for v in verdicts:
            try:
                ok = validate_verdict(v, pairs, claims)
                if ok["pair_id"] in self._latest(subject):
                    raise BeliefError("already resolved by the person; reopen it before judging again")
                have[ok["pair_id"]] = ok; saved += 1
            except BeliefError as e:
                refused.append({"pair_id": v.get("pair_id") if isinstance(v, dict) else None, "error": str(e)})
        self._write(subject, "verdicts.jsonl", have.values())
        return {"saved": saved, "refused": refused, "waiting": len(pairs) - len(have)}

    # ---- resolve and archive ----
    def _latest(self, subject):
        """pair_id -> the decision that stands. resolutions.jsonl is the archive: rows are added, never edited."""
        out = {}
        for x in self._read(subject, "resolutions.jsonl"):
            if x["action"] == "reopen":
                out.pop(x["pair_id"], None)
            else:
                out[x["pair_id"]] = x
        return out

    def _out(self, subject):
        """Statement ids that no longer count: retired by a decision, or gone from the notes."""
        ids = {g["id"] for g in self._read(subject, "gone.jsonl")}
        for x in self._latest(subject).values():
            ids |= set(x["retired"])
        return ids

    def resolve(self, subject, pair_id, action, note=None, text=None):
        v = {v["pair_id"]: v for v in self._read(subject, "verdicts.jsonl")}.get(pair_id)
        if not v:
            raise BeliefError(f"no verdict for {pair_id!r}; judge the pair first")
        if action not in ACTIONS:
            raise BeliefError(f"action must be one of {', '.join(ACTIONS)}")
        if pair_id in self._latest(subject):
            raise BeliefError("already resolved; reopen it first to decide again")
        note, text = (note or "").strip(), (text or "").strip()
        if action == "both" and len(note) < 5:
            raise BeliefError("'both' needs a note saying when each one applies")
        if action == "rewrite" and len(text) < 5:
            raise BeliefError("'rewrite' needs the new statement in text")
        if action != "rewrite" and text:
            raise BeliefError("text is only for 'rewrite'")
        if max(len(note), len(text)) > 2000:
            raise BeliefError("keep it under 2,000 characters")
        if SENSITIVE.search(note + " " + text) or PERSONALITY.search(note):
            raise BeliefError("refused: leave sensitive topics and judgments about the person out of it")
        a, b = pair_id.split("|"); claims = {c["id"]: c for c in self._read(subject, "claims.jsonl")}
        today, new_id = date.today().isoformat(), None
        if action == "rewrite":
            new_id = "settled#" + hashlib.sha1((pair_id + text).encode()).hexdigest()[:8]
            claims[new_id] = {"id": new_id, "subject": subject, "claim": text, "date": today, "source": "settled", "date_basis": "stated"}
            self._write(subject, "claims.jsonl", claims.values())
        row = {"pair_id": pair_id, "action": action, "note": note or None, "text": text or None, "new_id": new_id, "date": today,
               "retired": {"keep_a": [b], "keep_b": [a], "rewrite": [a, b]}.get(action, []), "label": v["label"], "reason": v["reason"], "a": claims[a], "b": claims[b]}
        self._write(subject, "resolutions.jsonl", self._read(subject, "resolutions.jsonl") + [row])
        return {"archived": pair_id, "retired": row["retired"], "open": sum(i["state"] == "open" for i in self.board(subject)["items"])}

    def reopen(self, subject, pair_id):
        cur = self._latest(subject).get(pair_id)
        if not cur:
            raise BeliefError("that one is not resolved")
        if cur["new_id"]:
            self._write(subject, "claims.jsonl", [c for c in self._read(subject, "claims.jsonl") if c["id"] != cur["new_id"]])
        self._write(subject, "resolutions.jsonl", self._read(subject, "resolutions.jsonl") + [{"pair_id": pair_id, "action": "reopen", "date": date.today().isoformat()}])
        return {"reopened": pair_id}

    def board(self, subject):
        """Everything the screens draw."""
        gone = {g["id"] for g in self._read(subject, "gone.jsonl")}; latest = self._latest(subject); out = self._out(subject)
        topics = defaultdict(list)
        for c in self._read(subject, "claims.jsonl"):
            topics[c["source"]].append({k: c.get(k) for k in ("id", "claim", "date", "date_basis")} | {"gone": c["id"] in gone})
        items = []
        for v in self._read(subject, "verdicts.jsonl"):
            if v["label"] == "compatible":
                continue
            r = latest.get(v["pair_id"]); a, b = v["pair_id"].split("|")
            state = "archived" if r else "fine" if v["label"] not in OPEN_LABELS else "closed" if {a, b} & out else "open"
            items.append({**v, "a": a, "b": b, "state": state, "resolution": {k: r[k] for k in ("action", "note", "text", "date")} if r else None})
        return {"subject": subject, "topics": [{"source": s, "claims": c} for s, c in sorted(topics.items())], "items": items}

    def fixes(self, subject):
        """What still has to change in the person's own notes for each decision to be true there."""
        gone = {g["id"] for g in self._read(subject, "gone.jsonl")}; todo, clean = [], 0
        for r in self._latest(subject).values():
            left = [r[k] for k in "ab" if r[k]["id"] in r["retired"] and r[k]["id"] not in gone]
            if r["retired"] and not left:
                clean += 1
            for i, c in enumerate(left):
                todo.append({"pair_id": r["pair_id"], "source": c["source"], "remove": c["claim"], "replace_with": r["text"] if i == 0 else None})
            if r["action"] == "both":
                todo.append({"pair_id": r["pair_id"], "source": r["a"]["source"], "add_note": r["note"], "to": [r["a"]["claim"], r["b"]["claim"]]})
        return {"todo": todo, "verified_clean": clean}

    def report(self, subject):
        claims = {c["id"]: c for c in self._read(subject, "claims.jsonl")}
        pairs = {p["pair_id"]: p for p in self._read(subject, "pairs.jsonl")}; vs = self._read(subject, "verdicts.jsonl")
        n = Counter(v["label"] for v in vs)
        when = lambda c: "undated" if not c["date"] else c["date"] if c["date_basis"] == "stated" else f"by {c['date']}"
        st = Counter(i["state"] for i in self.board(subject)["items"])
        out = [f"# Beliefs at odds: {subject}", "", f"{st['open']} open, {st['archived']} archived. " + f"{len(claims)} claims, {len(pairs)} pairs, {len(vs)} judged, {len(pairs)-len(vs)} waiting. " +
               ", ".join(f"{n[l]} {l.replace('_',' ')}" for l in LABELS) + ".", "",
               "\"by DATE\" means the statement had no date of its own, so the file's last-updated date is shown."]
        for l in LABELS[:3]:
            rows = [v for v in vs if v["label"] == l]
            if rows:
                out += ["", f"## {l.replace('_',' ').capitalize()} ({len(rows)})"]
            for v in rows:
                a, b = sorted((claims[i] for i in v["pair_id"].split("|")), key=lambda c: (c["id"] == v.get("newer_id"), c["date"] or ""))
                out += ["", f"**{v['reason']}**", ""] + [f"- {when(c)}: {c['claim']} (`{c['source']}`)" + (" ← holds now" if c["id"] == v.get("newer_id") else "") for c in (a, b)]
        return {"counts": {l: n[l] for l in LABELS}, "claims": len(claims), "pairs": len(pairs), "judged": len(vs), "open": st["open"], "archived": st["archived"], "markdown": "\n".join(out) + "\n"}

    def delete(self, subject, confirm=False):
        if confirm is not True:
            raise BeliefError("deleting is permanent; pass confirm: true")
        d = self._dir(subject)
        if not (d / "consent.json").exists():
            raise BeliefError(f"no claims for {subject!r}")
        shutil.rmtree(d)
        return {"deleted": subject}
