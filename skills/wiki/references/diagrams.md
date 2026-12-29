# Diagrams

Mermaid is the preferred way to show structure and flow, in vault pages and in
chat answers alike. When the content has parts and the connections between
them, steps in order, states, or a timeline, draw it first; then use prose for
what a diagram cannot carry: reasons, caveats, and evidence.

## Pick the diagram

| Content | Mermaid type |
|---|---|
| Architecture, data flow across services or owners | `flowchart LR` (or `TB`), one `subgraph` per system or owner |
| Who calls whom, in what order | `sequenceDiagram` |
| A lifecycle or status machine | `stateDiagram-v2` |
| A data model | `erDiagram` or `classDiagram` |
| A schedule or history | `gantt` or `timeline` |

Skip the diagram when it would only repeat a list of two or three steps, or
when the content is attributes of one thing (use a table).

## A diagram is a claim

- Every box and arrow needs the same evidence as a sentence. Draw only
  relationships you have read in the source or code; cite them in the prose or
  list next to the diagram.
- Show proposed, optional, or unverified parts as dashed edges (`-.->`) or a
  separate class, and say so in a one-line legend above the diagram that
  explains line styles and colors.
- When the facts change, update the diagram in the same transaction as the
  prose. Never leave the two disagreeing.

## Write it so it renders everywhere

- Use a fenced ```` ```mermaid ```` block. It renders in Obsidian, on GitHub,
  and in VS Code preview. Do not substitute images, ASCII art, or canvases
  unless the user asks.
- Keep node IDs short and ASCII (`DP`, `ST`); put the readable text in quoted
  labels: `DP[("depositsvr")]`, `A["label with spaces, CJK, or (punctuation)"]`.
  Break lines with `<br/>`. Quote edge labels: `A -->|"19 roses"| B`.
- Prefer the long-established types above. Newer or beta types may not render
  in the Mermaid version bundled with Obsidian.
- For `classDef` colors, also set `color:` so the text stays readable in dark
  themes.
- Keep one diagram under about 25 nodes. Split a larger one by subsystem or
  stage, and link the parts from the prose.
- Vault links inside a diagram (`click`, wikilinks in labels) are not graph
  edges and lint does not check them. Put links in the surrounding prose.

## Check before applying

Lint treats fenced code as data, so it does not catch a broken diagram. When
`npx` is available, render the block once outside the vault:

```bash
npx --yes -p @mermaid-js/mermaid-cli mmdc -i diagram.mmd -o /tmp/diagram.svg
```

Otherwise check that quotes, brackets, and `subgraph`/`end` pairs balance.
Never write the rendered image into the vault unless the user asks for it.
