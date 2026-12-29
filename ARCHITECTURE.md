# Architecture

## Five layers

- **Front-end:** Claude chat through the skill; the board (`beliefs/board.html`, three screens); the CLI. State: only the open tab and the draft being typed.
- **Back-end:** one folder per subject in `~/.belief-conflicts` (`BELIEFS_HOME` overrides). `resolutions.jsonl` is the archive.
- **Middleware:** 12 commands in `beliefs/registry.py`, used by the MCP server, the board and the CLI alike.
- **Middleware, AI:** one judgment step, `AI.pair.judge`. Input: two dated statements. Output: a label and a reason, checked by a validator. The model already running does it; no API key.
- **Infrastructure:** local Python 3, standard library only, no outside network calls. The board listens on 127.0.0.1, needs a per-session token, and can only read, resolve and reopen.

```mermaid
flowchart LR
  subgraph FE[Front-end]
    chat[Claude chat + skill]
    board[Board: Map, Conflicts, Archive]
    cli[beliefs CLI]
  end
  subgraph MW[Middleware]
    srv[server.py MCP stdio]
    web[board.py 127.0.0.1 + token]
    reg[registry.py 12 commands]
    core[core.py validate, pair, guard, resolve]
  end
  subgraph AI[Middleware: AI]
    judge[Calling model judges pairs]
  end
  subgraph BE[Back-end]
    files[(claims, pairs, verdicts, resolutions, gone, consent)]
  end
  subgraph IN[Infrastructure]
    py[Local Python 3.9+, no packages, no network]
  end
  chat --> srv --> reg --> core --> files
  chat --> judge --> srv
  board --> web --> reg
  cli --> reg
  py -. runs .-> srv
```

## Data

```mermaid
erDiagram
  SUBJECT ||--o{ CLAIM : "said"
  SUBJECT ||--|| CONSENT : "has"
  CLAIM ||--o{ PAIR : "is a or b"
  PAIR ||--o| VERDICT : "judged by"
  VERDICT ||--o{ RESOLUTION : "settled by"
  CLAIM ||--o| GONE : "left the notes"
  CLAIM { string id PK "source#hash" 
    string subject FK
    string claim
    date date
    string source
    string date_basis }
  PAIR { string pair_id PK "a|b"
    float score
    string origin }
  VERDICT { string pair_id PK
    string label
    string reason
    string newer_id FK }
  RESOLUTION { string pair_id FK
    string action
    string note
    string text
    date date
    string retired }
  GONE { string id PK
    date date }
  CONSENT { bool owner
    string given_by
    date date }
```

## States of a pair

```mermaid
stateDiagram-v2
  [*] --> waiting: MW.pair.list, MW.pair.nominate
  waiting --> open: AI.pair.judge (conflicting, changed)
  waiting --> fine: AI.pair.judge (different scope, compatible)
  open --> archived: MW.conflict.resolve (person decides)
  open --> closed: MW.conflict.resolve on another pair retires a side
  archived --> open: MW.conflict.reopen
  archived --> verified: MW.memory.import (old line is gone)
  verified --> archived: MW.memory.import (old line came back)
```

## Main workflow

```mermaid
sequenceDiagram
  actor U as Person
  participant B as Board (screens)
  participant M as Claude (judge, the model you are running)
  participant S as beliefs server (rules, $0)
  participant D as Store (JSONL files)
  U->>M: Where do my notes conflict?
  M->>S: MW.memory.import
  alt not the owner and no consent
    S-->>M: refused, nothing saved
  else allowed
    S->>D: claims
  end
  M->>S: MW.pair.list, MW.pair.nominate
  M->>S: AI.pair.judge
  S->>D: verdicts
  M->>S: FE.board.open
  S-->>B: local link with a one-time token
  B->>S: MW.board.read
  U->>B: This one holds
  B->>S: MW.conflict.resolve
  S->>D: resolutions (added, never edited)
  M->>S: MW.fix.list
  S-->>U: edits to make in the notes
  U->>M: Yes, make them
  M->>S: MW.memory.import again
  S-->>B: gone from your notes
```

## Commands

| Command | Process | Kind |
|---|---|---|
| `claims ingest` | MW.claim.ingest | rule |
| `memory import` | MW.memory.import | rule |
| `pairs list` | MW.pair.list | rule |
| `pairs nominate` | MW.pair.nominate | judgment in, rule check |
| `verdicts record` | AI.pair.judge | judgment, validated |
| `report show` | MW.report.show | rule |
| `board open` | FE.board.open | rule |
| `board data` | MW.board.read | rule |
| `conflicts resolve` | MW.conflict.resolve | human decision, validated |
| `conflicts reopen` | MW.conflict.reopen | rule |
| `fixes list` | MW.fix.list | rule |
| `subject delete` | MW.subject.delete | rule |

## Why each piece exists

- The board calls the registry instead of having its own routes, so a button and a chat command do the same thing.
- "Retired" and "archived" are worked out from the archive each time, so reopening needs no clean-up.
- Ids are a hash of the words, so importing an edited file again shows exactly which lines left.
