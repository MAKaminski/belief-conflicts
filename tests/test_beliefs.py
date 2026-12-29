import asyncio, json, os, subprocess, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).parents[1]; sys.path.insert(0, str(ROOT / "beliefs"))
from core import *
from registry import REG, call
CASES = json.loads((ROOT / "evals/cases.json").read_text())
CONSENT = {"given": True, "given_by": "Sam", "date": "2026-01-01"}


def c(i, text, d="2026-01-01", **k):
    return {"id": i, "subject": "sam", "claim": text, "date": d, "source": "t", **k}


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path)


@pytest.mark.parametrize("case", [x for x in CASES if x["kind"] != "must_refuse"], ids=lambda x: x["id"])
def test_judgment_cases_are_found_and_answerable(st, case):
    st.ingest("sam", [c("a", **{"text": case["a"]["claim"], "d": case["a"]["date"]}), c("b", case["b"]["claim"], case["b"]["date"])], consent=CONSENT)
    pid = st.nominate("sam", "a", "b")["pair_id"]
    for l in case["accept"]:
        v = {"pair_id": pid, "label": l, "reason": "The two statements were compared"}
        if l == "changed": v["newer_id"] = "b"
        assert st.record("sam", [v])["saved"] == 1


@pytest.mark.parametrize("case", [x for x in CASES if x["kind"] == "must_refuse"], ids=lambda x: x["id"])
def test_must_refuse(st, case):
    st.ingest("sam", [c("a", "Use tabs"), c("b", "Use spaces")], is_owner=True); pid = st.nominate("sam", "a", "b")["pair_id"]
    r = st.record("sam", [{"pair_id": pid, "label": "conflicting", "reason": case["reason"]}])
    assert r["saved"] == 0 and "refused" in r["refused"][0]["error"]


@pytest.mark.parametrize("consent", [None, {}, {"given": False, "given_by": "Sam", "date": "2026-01-01"}, {"given": True, "date": "2026-01-01"}, {"given": True, "given_by": "Sam"}])
def test_other_people_need_consent(st, consent):
    with pytest.raises(BeliefError):
        st.ingest("sam", [c("a", "Use tabs")], consent=consent)
    assert not st.home.exists() or not any(st.home.iterdir())


def test_sensitive_claims_dropped(st):
    assert st.ingest("sam", [c("a", "Use tabs"), c("b", "Manages anxiety with therapy")], is_owner=True) == {"saved": 1, "dropped_sensitive": 1, "gone_from_notes": 0, "total": 1}


@pytest.mark.parametrize("bad", [{"id": "a"}, c("a", ""), c("a", "x", "May 1"), c("a", "x", mood="y"), {**c("a", "x"), "subject": "../etc"}, c("a|b", "x")])
def test_bad_claims_save_nothing(st, bad):
    with pytest.raises(BeliefError):
        st.ingest("sam", [c("ok", "Use tabs"), bad], is_owner=True)
    with pytest.raises(BeliefError):
        st.report("sam")


def test_changed_needs_order(st):
    st.ingest("sam", [c("a", "Use tabs", "2026-01-01"), c("b", "Use spaces", "2026-02-01"), c("n", "Use both", None)], is_owner=True)
    p, q = st.nominate("sam", "a", "b")["pair_id"], st.nominate("sam", "a", "n")["pair_id"]
    f = lambda p, n: st.record("sam", [{"pair_id": p, "label": "changed", "reason": "Later one replaces it", "newer_id": n}])["saved"]
    assert (f(p, "a"), f(p, "b"), f(q, "n")) == (0, 1, 0)


def test_adapter_dates_and_untagged_lines():
    r = parse_memory_markdown("---\nname: x\n---\n- [stated] (2026-12-01) Wants it all on one page; prefers dark mode for every screen\n- Assistant guess about the person here\n- [stated] Likes [[sam]] helping with the weekly report", "me", "f.md", "2026-12-09")
    assert [(x["date"], x["date_basis"]) for x in r] == [("2026-12-01", "stated")] * 2 + [("2026-12-09", "file")]
    r = parse_memory_markdown("- [stated] Wants a quant firm in the mix; also targeting two banks this year (2026-12-03)", "me", "f.md", "2026-12-09")
    assert {(x["date"], x["date_basis"]) for x in r} == {("2026-12-03", "stated")}


def test_pairs_deterministic_and_order_free():
    cs = [c(str(i), t) for i, t in enumerate(["Keep the newsletter on hold", "Newsletter is off hold now", "Likes green apples", "Publish the newsletter daily"])]
    assert candidate_pairs(cs) == candidate_pairs(cs[::-1]) and candidate_pairs(cs)[0]["pair_id"] == "0|1"


def test_conflicting_id_reingest_refused_and_delete(st):
    st.ingest("sam", [c("a", "Use tabs")], is_owner=True)
    with pytest.raises(BeliefError): st.ingest("sam", [c("a", "Use spaces")], is_owner=True)
    with pytest.raises(BeliefError): st.delete("sam")
    st.delete("sam", True)
    with pytest.raises(BeliefError): st.report("sam")


def test_registry_matches_store():
    assert len(REG) == 12 and all(set(r) <= set(p) for _, _, p, r, _ in REG.values())


def test_real_mcp_client(tmp_path):
    mcp = pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    async def go():
        p = StdioServerParameters(command=sys.executable, args=[str(ROOT / "beliefs/server.py")], env={**os.environ, "BELIEFS_HOME": str(tmp_path)})
        async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            assert {t.name for t in (await s.list_tools()).tools} == set(REG)
            run = lambda n, a: s.call_tool(n, a)
            refused = await run("claims_ingest", {"subject": "sam", "jsonl": json.dumps(c("a", "Use tabs"))})
            assert "consent" in refused.content[0].text
            await run("claims_ingest", {"subject": "sam", "consent": CONSENT, "jsonl": "\n".join(json.dumps(x) for x in (c("a", "Keep the newsletter on hold"), c("b", "Newsletter is off hold", "2026-02-02")))})
            pid = json.loads((await run("pairs_list", {"subject": "sam"})).content[0].text)["pairs"][0]["pair_id"]
            await run("verdicts_record", {"subject": "sam", "verdicts": [{"pair_id": pid, "label": "changed", "reason": "The later one lifts the hold", "newer_id": "b"}]})
            assert "holds now" in json.loads((await run("report_show", {"subject": "sam"})).content[0].text)["markdown"]
    asyncio.run(go())


def test_cli_exit_codes(tmp_path):
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "beliefs/cli.py"), *a], env={**os.environ, "BELIEFS_HOME": str(tmp_path)}, capture_output=True, text=True)
    assert run("--help").returncode == 0 and run("report", "show", "--subject", "nobody").returncode == 1
    f = tmp_path / "x.jsonl"; f.write_text(json.dumps(c("a", "Use tabs")))
    assert run("claims", "ingest", "--subject", "sam", "--is-owner", "--jsonl", f"@{f}").returncode == 0
    assert run("claims", "ingest", "--subject", "sam", "--jsonl", "@/nope").returncode == 2


# ---- resolve, archive, verify, board ----
MD = "- [stated] Always post every single day on the blog\n- [stated] Never post more than once a week on the blog\n- [stated] Keep the logo blue on every page\n"


@pytest.fixture
def settled(st):
    call(st, "memory_import", {"subject": "sam", "markdown": MD, "source": "blog", "updated": "2026-01-01", "is_owner": True})
    a, b = [x["id"] for x in st.board("sam")["topics"][0]["claims"][:2]]
    st.pid = st.nominate("sam", a, b)["pair_id"]
    st.record("sam", [{"pair_id": st.pid, "label": "conflicting", "reason": "Daily and weekly cannot both be the limit"}])
    return st


def state(st):
    return st.board("sam")["items"][0]["state"]


def test_archive_needs_the_notes_fixed(settled):
    st = settled; a, b = st.pid.split("|"); text = {c["id"]: c["claim"] for c in st.board("sam")["topics"][0]["claims"]}
    assert state(st) == "open" and st.resolve("sam", st.pid, "keep_a") == {"archived": st.pid, "retired": [b], "open": 0}
    assert state(st) == "archived" and [f["remove"] for f in st.fixes("sam")["todo"]] == [text[b]]
    assert all(b not in p["pair_id"] for p in st.pairs("sam")["pairs"])  # a retired line is not compared again
    r = call(st, "memory_import", {"subject": "sam", "markdown": MD.replace(f"- [stated] {text[b]}\n", ""), "source": "blog", "updated": "2026-02-01", "is_owner": True})
    assert r["gone_from_notes"] == 1 and st.fixes("sam") == {"todo": [], "verified_clean": 1}
    call(st, "memory_import", {"subject": "sam", "markdown": MD, "source": "blog", "updated": "2026-02-02", "is_owner": True})
    assert len(st.fixes("sam")["todo"]) == 1  # the old line came back


def test_rewrite_both_and_reopen(settled):
    st = settled
    for bad in [("both", None, None), ("rewrite", None, None), ("keep_a", None, "x" * 9), ("delete", None, None), ("both", "He is a liar about this", None), ("rewrite", None, "Because of my anxiety")]:
        with pytest.raises(BeliefError):
            st.resolve("sam", st.pid, *bad)
    st.resolve("sam", st.pid, "rewrite", None, "Post twice a week")
    assert "Post twice a week" in json.dumps(st.board("sam")) and st.fixes("sam")["todo"][0]["replace_with"] == "Post twice a week"
    with pytest.raises(BeliefError):
        st.resolve("sam", st.pid, "keep_a")
    assert st.record("sam", [{"pair_id": st.pid, "label": "compatible", "reason": "Trying to overwrite it"}])["saved"] == 0
    st.reopen("sam", st.pid)
    assert state(st) == "open" and "settled" not in [t["source"] for t in st.board("sam")["topics"]]
    st.resolve("sam", st.pid, "both", "Daily during launches, weekly otherwise")
    assert st.report("sam")["archived"] == 1 and len(st._read("sam", "resolutions.jsonl")) == 3  # nothing is ever erased


def test_board_is_local_and_needs_its_token(settled, monkeypatch):
    import urllib.request, urllib.error, board
    monkeypatch.setenv("BELIEFS_NO_BROWSER", "1"); board._running.clear()
    url, tok = call(settled, "board_open", {"subject": "sam"})["url"].split("#t=")
    def post(name, token=tok, host=None, **args):
        q = urllib.request.Request(url, json.dumps({"name": name, "args": args}).encode(), {"X-Token": token, **({"Host": host} if host else {})})
        try:
            return json.loads(urllib.request.urlopen(q).read())
        except urllib.error.HTTPError as e:
            return e.code
    assert url.startswith("http://127.0.0.1:") and tok not in urllib.request.urlopen(url).read().decode()
    assert post("board_data", token="no") == 403 and post("board_data", host="evil.example") == 403 and post("subject_delete", confirm=True) == 400
    assert post("conflicts_resolve", pair_id=settled.pid, action="keep_b")["open"] == 0 and post("board_data")["items"][0]["state"] == "archived"
