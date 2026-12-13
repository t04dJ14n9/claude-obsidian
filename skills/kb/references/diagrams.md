# Diagrams

Pick the lightest form that explains the idea.

| Need | Use | Files |
| --- | --- | --- |
| Most diagrams | Mermaid, fenced in the note | none; renders in GitHub, Lumiere, Obsidian |
| A big graph Mermaid lays out badly | D2, exported to SVG | `diagrams/<name>.d2` and `.svg` |
| Step by step or animated (how a GPU runs a kernel) | SeeCode | `diagrams/<name>.seecode.json`, built `<name>.html` and `<name>.svg` |
| A 3D machine taken apart | teardown (three.js), only when asked | `diagrams/<name>.html` |

Put diagram files in the project's `diagrams/` folder, or
`resources/diagrams/` when shared. Embed the static picture and link the
interactive page, so every viewer gets something:

```markdown
![GPU architecture](../diagrams/gpu-architecture.svg)

[Open the step-by-step version](../diagrams/gpu-architecture.html)
```

Clicking the link opens the page in a browser (in VS Code, Lumiere opens it
in the integrated browser). Static step-by-step: a numbered list of Mermaid
blocks, one per step, each with one sentence.

Keep the source file next to what is built from it. `kb lint` warns when a
`*.seecode.json` has no built `.html`, and notes when the page is older than
its source. Build tools are the owner's choice; kb only checks the files.
