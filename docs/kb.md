# kb: a light OKF 0.3 knowledge base

`kb` is an opt-in layer in this fork for a personal knowledge base built
around reading papers and books. It sits beside the existing `wiki`
workflow and changes nothing about it.

- **Format:** an OKF 0.3 bundle. Every note is plain
  Markdown with YAML frontmatter and a `type`; `index.md` and `log.md` follow
  OKF sections 8 and 9. Any Markdown editor works: Obsidian, VS Code with
  Lumiere, GitHub.
- **Layout:** PARA for work (`projects/`, `areas/`, `resources/`,
  `archives/`) and hand-written maps of content (MOCs) in `resources/mocs/`
  for knowledge.
- **Weight:** Python 3.11 standard library only, about 4,000 lines. Git is
  the transaction log. No ledgers, journals or approval files.
- **Platforms:** Linux, macOS and native Windows. No POSIX-only calls; file
  names are checked for Windows-reserved names and characters.

## Layout

```text
index.md                 OKF root: okf_version, title, description, license
log.md                   newest day first
kb.json                  settings (bundle root, extractors, allowed hosts, review)
inbox/                   untyped drops, sorted later
daily/                   YYYY-MM-DD.md, holds ## Review ratings
projects/<slug>/         overview.md, notes/, assets/, log.md
areas/
resources/
  notes/                 your own notes (type: Note)
  mocs/                  maps of content (type: MOC)
  sources/<slug>/        one folder per paper, book, article
    <slug>.md            your notes on it (type: Paper, Book, Article ...)
    source.pdf           the file, in Git LFS
    source.extract.md    extracted text (optional, from your extractor)
    source.annotations.json   copy of the Lumiere highlights sidecar
  diagrams/              diagram sources and generated pages
archives/
agent/                   inventory.md and imported skills (type: Skill)
```

Each paper's folder is visible to Obsidian (unlike `.raw/`), so you open the
PDF next to your notes. The note's `## Highlights` block is regenerated from
Lumiere's sidecar by `kb pdf sync`: page link, colour and your comment.
Lumiere does not store the highlighted text, so kb never invents quotes.

## Commands

All write commands plan first. `--dry-run` prints the plan and its
`plan_sha256`; `--expect-plan SHA` applies only that plan. Multi-file writes
refuse paths with uncommitted Git changes unless `--allow-dirty`
(`log.md` and `index.md` never block). `--commit` commits exactly the
changed paths. kb never pushes.

| Command | What it does |
|---|---|
| `kb init DIR` | New vault: kb.json, OKF root index, log, PARA folders, Reading MOC |
| `kb new TYPE TITLE` | Note from a template (Project, Area, MOC, Note, Paper, Book, ...) |
| `kb capture FILE` | Copy a PDF, page or file into its own source folder (create-only) |
| `kb capture URL --fetch` | Same, for a host listed in `kb.json` `network.allowed_hosts` |
| `kb pdf sync NOTE` | Rewrite the Highlights block from the Lumiere sidecar |
| `kb index [--check]` | Regenerate folder `index.md` files and the root block |
| `kb lint [--strict] [--json]` | OKF 0.3 conformance plus kb conventions (read-only) |
| `kb stale` | Notes past `stale_after` (read-only) |
| `kb recheck NOTE [--fetch] [--record] [--mark-stale]` | Have the sources changed? |
| `kb review [--write]` | Notes due for recall today (FSRS-6), optionally into the daily note |
| `kb verify NOTE` | You, a human, record that you checked a note. Refused in agent sessions |
| `kb agent inventory` / `kb agent import DIR` | Keep the agent setup in the vault |
| `kb aris dedup WORKSPACE [--capture]` | Which ARIS workspace PDFs are already in the vault |
| `kb doctor` | Lock, interrupted write, root index, time zone |

Run it as `python3 scripts/kb.py ...` from the plugin, or point at a vault
from anywhere with `--vault`, `KB_VAULT`, or a `.kb.json` pointer file in a
parent folder (handy for a `ghq` tree).

## Links and claims

- Links are standard Markdown links with relative paths and percent-encoded
  spaces, so they work in Obsidian, Lumiere, GitHub and OKF readers. Wikilinks
  get a lint warning, because OKF does not count them as links.
- Cite a web page by capturing it when a note relies on it, and with a plain
  link when you only point to it.
- A claim cites a source with an OKF footnote whose label is a `sources[].id`.
  `kb recheck` compares the captured file's hash, the arXiv version, the
  `Last-Modified` date or the text hash. It sets `stale_after` only when a
  source changed; it never invents a date.

## Review

Notes with `x-kb-learned` and a `## Recall` section are review items. Rate
them in the daily note (`**Rating:** again|hard|good|easy`). kb replays those
ratings through FSRS-6 with the published default weights and 0.9 desired
retention, so no schedule is stored. Five a day by default, lowest recall
first.

## Diagrams

Mermaid inline by default. For step-by-step or interactive diagrams, keep a
source file in `resources/diagrams/` and the generated HTML page beside it;
the note links to the page, which opens in a browser. Lint reports a diagram
source with no built page or an outdated one. See
`skills/kb/references/diagrams.md`.

## Lint rules

Rule names are `family/name`. Errors break OKF conformance or lose data
(unparseable frontmatter, links out of the bundle, unencoded spaces, a
captured file whose hash changed). Warnings are kb conventions. Info lines
are hints. `kb.json` `lint.disable` takes exact names or a family glob such
as `links/*`. The full list is in `skills/kb/references/lint.md`.
