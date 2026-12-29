# belief-conflicts 0.2.0

Keeps a knowledge base straight. Finds where someone's notes disagree, shows it, lets them settle it, and archives the decision. A Claude plugin: one local MCP server, three screens, one skill, one CLI.

## Launch

In Claude Code:

```
/plugin install belief-conflicts --marketplace MAKaminski/belief-conflicts
```

Then ask "where do my notes conflict?" and "open the board". Or clone this repo and use a terminal:

```
$ python3 beliefs/cli.py claims ingest --subject sam --is-owner --jsonl @claims.jsonl
{ "saved": 42, "dropped_sensitive": 1, "total": 42 }
$ python3 beliefs/cli.py claims ingest --subject lee --jsonl @lee.jsonl
error: refused: this is not the owner's own data, so consent {given: true, given_by, date} from the person is required
```

## What it runs and stores

- **Runs:** one local Python script (`beliefs/server.py`), standard library only. Needs Python 3.9 or later as `python3`. It installs nothing.
- **Opens:** only when you ask for the board, a page on `127.0.0.1` in your browser. It needs a one-time token and can only read, settle and reopen.
- **Stores:** the statements you import, in plain files in `~/.belief-conflicts` on your computer, until you run `subject delete`.
- **Sends:** nothing. The scripts make no outside network calls. Claude itself reads the statements to compare them, as with anything else in your chat.
- **Edits your notes:** never by itself. It lists the edits; Claude makes them only after you say yes.

## Ingestion format

JSONL, one single statement per line.

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Unique per subject, no `\|` |
| `subject` | yes | Slug for whose belief it is |
| `claim` | yes | One statement, 2,000 characters or fewer |
| `date` | yes | `YYYY-MM-DD`, or `null` if unknown |
| `source` | yes | Where it was said |
| `scope` | no | Where it applies, e.g. "work email" |
| `quote` | no | Exact words |
| `date_basis` | no | `stated`, `file` (only the file's date is known) or `unknown` |

```
{"id":"n1","subject":"sam","claim":"Pausing the newsletter for now","date":"2026-03-02","source":"notes.md"}
```

`memory import` turns `- [stated] ...` memory lines into this format. Untagged lines are skipped, because they may be an assistant's guess.

**Anyone else's data needs their consent**: `{"given": true, "given_by": "Lee", "date": "2026-01-05"}`. The tool records what it is told; it cannot check that consent is real.

## Labels

| Label | Meaning |
|---|---|
| `conflicting` | Both seem to hold now and acting on one breaks the other |
| `changed` | The later one replaces the earlier; needs dates and `newer_id` |
| `different_scope` | Both hold, for different things |
| `compatible` | No tension |

## The screens

`python3 beliefs/cli.py board open --subject sam` prints a link that works on this computer only, until you stop it.

| Screen | Shows | Actions |
|---|---|---|
| Map | Every statement as a dot by topic; a line joins two that disagree | Click a line or a coloured dot to open that conflict |
| Conflicts | Both dated statements, side by side, and why they clash | This one holds, Both are true, Write a new one, Not a conflict |
| Archive | What was decided and when; whether the old line is still in the notes | Reopen, Copy the note fixes for Claude |

**A decision and a clean note are two things.** Archiving saves the decision. The conflict is really gone when the old line has left the notes, so import the file again after editing and the archive marks it.

The archive is append-only: reopening adds an entry, it never erases one.

How it is built: [ARCHITECTURE.md](ARCHITECTURE.md).

## Tests

`python3 -m pytest -q tests`. `evals/cases.json` holds the golden, edge and must-refuse cases.

## Limits

- The board needs Claude running on your own computer. In a cloud session the link will not open for you; settle conflicts in chat there.
- For "both are true" the tool cannot check that your note was edited; it only lists the edit.
- Pairing matches words, so it misses conflicts phrased differently. The skill has the model read the claims and nominate those.
- The sensitive-topic and personality checks are English keyword lists. They miss paraphrases and sometimes drop harmless lines (for example, "race"). Leave sensitive notes out before importing.
- The tests check that verdicts are well formed and refusals fire. They do not measure how often a model picks the right label; the eval cases are there to do that.

## License

MIT
