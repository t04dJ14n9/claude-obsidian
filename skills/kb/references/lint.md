# kb lint rules

`kb lint` checks OKF 0.3 conformance first, then kb conventions. Errors exit 1;
`--strict` also fails on warnings; `-v` shows notes (info). Turn a rule off in
`kb.json`: `"lint": {"disable": ["kb/orphan-note"]}` (or `"links/*"`).
Lint reads only the bundle: never dot folders, never writes.

| Rule | Level | Meaning |
| --- | --- | --- |
| okf/frontmatter-invalid | error | frontmatter is not a YAML mapping (OKF 11.1) |
| okf/index-frontmatter | error | a subfolder `index.md` has frontmatter (OKF 8) |
| okf/log-frontmatter, okf/log-heading | error | `log.md` has frontmatter, or a heading that is not `## YYYY-MM-DD` (OKF 9) |
| okf/log-order, okf/log-duplicate-date | warning | log dates not newest first, or repeated |
| okf/link-encoding | error | a link path has an unencoded space (OKF 6) |
| links/outside-bundle | error | a link or path field leaves the bundle |
| okf/root-index | warning | no root `index.md` with `okf_version` |
| okf/not-concept | warning | Markdown without `type` (OKF 3.2: validators should warn) |
| okf/source-resource, okf/source-id-duplicate | warning | a `sources` entry without `resource`, or a repeated id |
| okf/generated, okf/verified | warning | `generated` without `by`; a `verified` event without `by` and `at` |
| okf/status, okf/superseded-by | warning | status outside draft, stable, deprecated; `superseded_by` without deprecated |
| okf/stale-after | warning | `stale_after` is not an instant (treated as stale) |
| okf/case-collision | warning | two paths differ only by case |
| links/broken, links/case, links/fragment | warning | missing target, wrong case, no matching heading |
| links/wikilink | warning | `[[...]]` is not an OKF link |
| links/hidden-target | warning | a link into a dot folder |
| index/missing, index/stale | warning | run `kb index` |
| kb/required-field | warning | a type's kb field is missing |
| kb/source-note, kb/source-file | warning, error | source folder without `<slug>.md`, or its file missing |
| kb/source-hash | error | the captured file (or its LFS pointer) no longer matches `x-kb-sha256` |
| kb/frontmatter-unsupported | warning | kb's small YAML reader cannot check it (anchors, tags) |
| content/footnote-undefined | warning | a footnote reference with no definition |
| diagrams/unbuilt | warning | a `.seecode.json` with no built `.html` |
| claims/stale, claims/unattributed | info | past `stale_after`; a footnote label that is no `sources[].id` |
| content/lfs-pointer | info (error with `--require-content`) | the file is a Git LFS pointer |
| kb/orphan-note, kb/inbox-typed, kb/highlights-unsynced, diagrams/outdated, links/root-relative | info | housekeeping |
