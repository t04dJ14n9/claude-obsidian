# Reading papers and books

## Capture

```bash
$KB capture ~/Downloads/2401.12345v2.pdf --title "Efficient Streaming LMs with Attention Sinks"
```

This makes `resources/sources/2401.12345-efficient-streaming-lms-with-attention-sinks/`:

| File | What |
| --- | --- |
| `<slug>.md` | the reading note (type Paper, Book or Article); named after its folder so search and graph views show a real name |
| `source.pdf` | the file, byte for byte; `x-kb-sha256` in the note; lint reports a changed file |
| `source.extract.md` | text for search and for the agent, from the extractor in `kb.json` |
| `source.annotations.json` | Lumiere's highlight sidecar, copied in by `kb pdf sync` |
| `figures/` | crops the note embeds (optional) |

- Duplicates are refused: same bytes, or same arXiv id (another version).
- PDF text extraction is a command you choose, run without a shell:
  `"extractors": {"pdf": {"name": "pymupdf4llm", "command": ["python3", "tools/extract.py", "{input}", "{output}"]}}`.
  With none set, capture still works and says so.
- Web pages: capture a copy only when the note will rely on the page (cite it,
  quote it, check it later). To only point somewhere, write a plain link.
  `kb capture URL --fetch` works only for hosts in `network.allowed_hosts`,
  which only the owner adds. Otherwise save the page and run
  `kb capture page.html --resource URL`. HTML gets a plain-text
  `source.extract.md` and `x-kb-text-sha256` for later rechecks.
- After capture, link the note from a MOC (the Reading MOC by default).

## Read in Lumiere, then sync highlights

Open `source.pdf` in VS Code or Cursor with Lumiere and highlight. Lumiere
stores annotations in `.lumiere/pdf-annotations/<sha256 of the PDF>.json`
(setting `lumiere.pdf.annotations.folder`; mirror it in `kb.json`
`annotations.folder`). Then:

```bash
$KB pdf sync resources/sources/<slug>/<slug>.md     # or --all
```

The note's `## Highlights` gets a generated block: page link, colour and your
comment for each highlight, in reading order. Lumiere does not store the
highlighted words, so kb does not write any. To quote, open the page and copy
the words yourself (or have the agent read `source.extract.md` and check the
page). Do not edit inside the highlight markers; write below them.

## The reading note

Fill, in this order: `description` (one sentence, used by indexes), Summary,
Key points with page links and source footnotes, then `## Recall`: three to
five questions you should answer from memory. Set `x-kb-reading` to `reading`
or `done` and, once you have learned it, `x-kb-learned: YYYY-MM-DD` so review
schedules it.

## Books

One `type: Book` note for the whole book in its source folder, and
`chapters/<nn>-<slug>.md` (type `Book Chapter`) for chapters you take notes
on, linked from the book note. Recall questions can sit in each chapter.
