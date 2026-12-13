# Research intake (ARIS) and agent setup

## ARIS

ARIS runs its literature search and experiments in its own repository (under
ghq). The vault keeps what is worth keeping, once.

```bash
$KB aris dedup ~/ghq/github.com/<owner>/auto-research          # read-only: known vs new PDFs
$KB aris dedup ~/ghq/github.com/<owner>/auto-research --capture --dry-run
```

- A paper is known when its bytes match a captured source, or its arXiv id
  matches one (another version).
- `--capture` captures the new PDFs as Paper sources; then link them from a
  MOC and write the reading notes as in reading.md.
- A track the owner is actively steering gets a `Project` folder; a finished
  survey becomes a `Report` in that project; ideas and negative results
  become `Note`s linked from a MOC. Code, data and LaTeX stay in the ARIS
  repository.

## Agent setup as knowledge

```bash
$KB agent inventory          # agent/inventory.md: skills, subagents, plugins, MCP servers, hooks (names only)
$KB agent import ~/.claude/skills/<name>   # copy into agent/skills/<name>/, add type: Skill
```

- Inventory reads `.claude/settings.json`, `.claude/skills/`,
  `.claude/agents/` and `.mcp.json`, and writes names and descriptions only:
  never `settings.local.json`, environment values, commands or secrets.
- Import copies (never moves) and refuses symbolic links and secret-looking
  files. Claude Code ignores the added `type` key.
