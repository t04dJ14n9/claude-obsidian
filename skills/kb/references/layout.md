# Layout: PARA for work, maps of content for knowledge

```text
<vault>/                      kb.json, OKF bundle root (bundle: "." by default)
  index.md                    okf_version "0.3", title, description, license; home page
  log.md                      "## YYYY-MM-DD" newest first, "* **Kind**: prose"
  projects/<slug>/            type: Project in overview.md; notes/, assets/, diagrams/, log.md
  areas/<slug>.md             type: Area, one short note per responsibility
  resources/
    mocs/<slug>.md            type: MOC, hand-written entry points (Reading MOC is seeded)
    notes/<slug>.md           type: Note, one idea each, reached from a MOC
    sources/<slug>/           one folder per paper, book or page (see reading.md)
  archives/                   finished projects and areas, same shape
  daily/YYYY-MM-DD.md         type: Daily: Plan, Log, Review, Reflection
  inbox/                      untyped drops; file them later
  agent/                      skills and inventory kept with the knowledge
  templates/<Type>.md.tmpl    optional overrides; .tmpl keeps them out of the bundle
  .kb/                        lock and crash marker only, git-ignored
```

- Folder names are in `kb.json` `folders`; change them there, not in code.
- A project is a folder so it archives by moving one folder. Its `overview.md`
  carries `x-kb-project-status` and `x-kb-area` (a link or name of the area).
- MOCs are written by hand: a short intro, then sections of links with a line
  each on why to read it. Every `Note` should be linked from a MOC
  (`kb/orphan-note`).
- `index.md` files are generated listings (OKF 8). The root `index.md` keeps
  its frontmatter and hand-written text; only the block between
  `<!-- kb:index:start -->` and `<!-- kb:index:end -->` is regenerated. A
  hand-written `index.md` in a subfolder is never overwritten. Daily notes,
  the inbox and the inside of source folders are not indexed.
- `kb init` writes `.gitattributes` (Markdown as LF text, PDFs and images in
  Git LFS) and `.gitignore` (`.kb/`). Install Git LFS before the first PDF.
- Code lives outside the vault, under the ghq root. A `.kb.json` pointer
  (`{"vault": "../../vaults/personal"}`) at the ghq host folder lets `kb`
  find the vault from any checkout below it. A `Repository` note records the
  repo URL in `resource` and the checkout path in `x-kb-code-path`.

## Note types

| Type | Home | kb fields |
| --- | --- | --- |
| Project | projects/<slug>/overview.md | x-kb-project-status, x-kb-area |
| Area | areas/ | x-kb-review-cadence |
| MOC | resources/mocs/ | |
| Note | resources/notes/ | x-kb-maturity, x-kb-learned for review |
| Paper, Book, Article | resources/sources/<slug>/ | resource, x-kb-file, x-kb-sha256, x-kb-reading |
| Book Chapter | inside a book's chapters/ | |
| Repository | resources/notes/ | resource, x-kb-code-path |
| Report, Daily, Skill | anywhere, daily/, agent/skills/ | |

OKF needs only `type`. kb keys are `x-kb-*`, which every OKF consumer keeps.
Unknown types are fine; add a template in `templates/<Type>.md.tmpl` for a new
one.
