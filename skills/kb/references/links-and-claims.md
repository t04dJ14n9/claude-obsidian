# Links and claims

## Link format

- Standard Markdown links, relative to the note: `[GPU memory](../notes/gpu-memory.md)`.
  They work in Obsidian (with "Use [[Wikilinks]]" off and "New link format:
  relative path"), VS Code, Lumiere and GitHub, and they are OKF links.
- Percent-encode spaces and `#`, `%`, `(` `)` in paths: `my%20note.md`.
- Link a heading with GitHub's slug: `overview.md#whats-left`.
- `/`-rooted links resolve from the bundle root. They work when the bundle is
  the vault root (the default); lint notes them otherwise.
- Wikilinks are not OKF links; lint warns. Links leaving the bundle, or into
  dot folders, are errors because OKF consumers must not follow them.

## Citing a claim

Record each source once in frontmatter and cite by id:

```markdown
---
sources:
  - { id: "2401.12345", resource: ./source.pdf, title: Attention Sinks }
  - { id: vllm-docs, resource: "https://docs.vllm.ai/en/latest/", title: vLLM docs, last_modified: "2026-11-02T00:00:00Z" }
---
Keeping the first four tokens restores perplexity ([p. 5](source.pdf#page=5))[^2401.12345].

[^2401.12345]: Attention Sinks
```

The footnote label is the join key into `sources` (OKF 5.1); the page link
beside it is the locator. Never cite a page you did not check.

## Is a claim still current?

- `stale_after` (an absolute UTC instant) is the only freshness signal OKF
  consumers read. Set it only when you know a review date (a version that will
  ship, a price that expires). Never invent one.
- `kb stale` lists notes past `stale_after`, and malformed values.
- `kb recheck NOTE` re-hashes the captured file and, with `--fetch` (allowed
  hosts only), compares each URL source: arXiv latest version, `Last-Modified`
  against `sources[].last_modified`, page text against `x-kb-text-sha256`. It
  prints which claims (lines) cite a changed source.
- `kb recheck NOTE --fetch --record --mark-stale` writes `x-kb-checked`, and
  sets `stale_after` to now only when a source was found changed.
- A human check is `kb verify NOTE` (owner only), which appends
  `verified: {by: human:<id>, at}`. OKF counts it as current while it is not
  older than `generated.at`; an agent rewrite after that makes it stale.
