"""Lumiere PDF highlights into a source note (design section 4.5).

Lumiere (the VS Code / Cursor extension) keeps PDF annotations out of the PDF,
in a JSON sidecar named after the PDF's SHA-256:
`<lumiere.pdf.annotations.folder>/<sha256>.json` (default
`.lumiere/pdf-annotations`). `kb pdf sync` copies that sidecar into the source
folder as `source.annotations.json`, so the folder carries the highlights
with it, and rewrites the block between the highlight markers in the note.

The sidecar stores where a highlight is, its colour and its comment, but not
the highlighted words. The note therefore lists page, colour and comment with
a link to the page; it never invents a quote. Writing the words is a reading
task for the human or the agent with the PDF open.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .core import KbError, Plan, Vault, sha256_bytes, sha256_file
from .notes import read_note
from . import yamlish

START = "<!-- kb:highlights:start -->"
END = "<!-- kb:highlights:end -->"
SIDECAR_NAME = "source.annotations.json"
COLOURS = {
    "#fff59d": "yellow",
    "#ffeb3b": "yellow",
    "#ffff00": "yellow",
    "#a5d6a7": "green",
    "#c5e1a5": "green",
    "#90caf9": "blue",
    "#81d4fa": "blue",
    "#f48fb1": "pink",
    "#ffcc80": "orange",
    "#ce93d8": "purple",
    "#ef9a9a": "red",
}


@dataclass
class Highlight:
    page: int  # 1-based
    colour: str
    comment: str
    replies: list[str]
    top: float
    left: float
    kind: str


def colour_name(value: Any) -> str:
    if not isinstance(value, str):
        return "highlight"
    return COLOURS.get(value.lower(), value.lower())


def _text(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, dict):  # some producers wrap rich text
        for key in ("text", "str", "value"):
            if isinstance(value.get(key), str):
                return " ".join(value[key].split())
    return ""


def parse_sidecar(data: dict[str, Any]) -> list[Highlight]:
    """Highlights from a Lumiere sidecar, version 2 or the legacy version 1."""
    if not isinstance(data, dict):
        raise KbError("bad_sidecar", "the annotation sidecar is not a JSON object")
    version = data.get("version")
    found: list[Highlight] = []
    if version == 2 or "bundle" in data:
        bundle = data.get("bundle") or {}
        positions: dict[int, int] = {}
        for page in bundle.get("pages", []) or []:
            ref = (page or {}).get("page", {}) or {}
            if isinstance(ref.get("objectNumber"), int) and isinstance(page.get("position"), int):
                positions[ref["objectNumber"]] = page["position"]
        for item in bundle.get("items", []) or []:
            info = (item or {}).get("data") or {}
            kind = str(info.get("subtype", "")).lower()
            if kind not in {"highlight", "underline", "squiggly", "strikeout", "text", "freetext"}:
                continue
            obj = (info.get("page") or {}).get("objectNumber")
            if obj not in positions:
                continue
            rect = info.get("rect") or [0, 0, 0, 0]
            replies = [
                _text(r.get("contents") if isinstance(r, dict) else r)
                for r in (info.get("replies") or info.get("reply") or [])
                if isinstance(info.get("replies") or info.get("reply"), list)
            ]
            found.append(
                Highlight(
                    page=positions[obj] + 1,
                    colour=colour_name(info.get("color")),
                    comment=_text(info.get("contents")),
                    replies=[r for r in replies if r],
                    top=-float(rect[3]) if len(rect) == 4 else 0.0,
                    left=float(rect[0]) if len(rect) == 4 else 0.0,
                    kind=kind,
                )
            )
    elif version == 1 or "annotations" in data:
        for item in data.get("annotations", []) or []:
            ann = (item or {}).get("annotation", item) or {}
            if not isinstance(ann.get("pageIndex"), int):
                continue
            rect = ann.get("rect") or [0, 0, 0, 0]
            found.append(
                Highlight(
                    page=ann["pageIndex"] + 1,
                    colour=colour_name(ann.get("color")),
                    comment=_text(ann.get("contents")),
                    replies=[],
                    top=-float(rect[3]) if len(rect) == 4 else 0.0,
                    left=float(rect[0]) if len(rect) == 4 else 0.0,
                    kind=str(ann.get("subtype", "highlight")).lower(),
                )
            )
    else:
        raise KbError("bad_sidecar", f"unknown annotation sidecar version {version!r}")
    found.sort(key=lambda h: (h.page, h.top, h.left))
    return found


def render_block(highlights: list[Highlight], pdf_name: str) -> str:
    lines = [START]
    if not highlights:
        lines.append("No highlights yet.")
    for h in highlights:
        what = h.colour if h.kind == "highlight" else f"{h.colour} {h.kind}"
        line = f"* [p. {h.page}]({pdf_name}#page={h.page}) {what}"
        if h.comment:
            line += f": {h.comment}"
        lines.append(line)
        for reply in h.replies:
            lines.append(f"  * {reply}")
    lines.append(END)
    return "\n".join(lines)


def splice(body: str, block: str) -> str:
    if START in body and END in body and body.index(START) < body.index(END):
        before, rest = body.split(START, 1)
        _, after = rest.split(END, 1)
        return before + block + after
    marker = "\n## Highlights\n"
    if marker in body:
        head, tail = body.split(marker, 1)
        rest = tail.lstrip("\n")
        return head + marker + "\n" + block + "\n" + ("\n" + rest if rest else "")
    if not body.endswith("\n"):
        body += "\n"
    return body + "\n## Highlights\n\n" + block + "\n"


def find_sidecar(vault: Vault, pdf: Path) -> Path | None:
    digest = sha256_file(pdf)
    folder = vault.config.get("annotations", {}).get("folder") or ".lumiere/pdf-annotations"
    candidates = [vault.root / folder / f"{digest}.json", pdf.parent / folder / f"{digest}.json"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def source_pdf(note_path: Path) -> Path:
    note = read_note(note_path)
    name = note.meta.get("x-kb-file") or "source.pdf"
    pdf = note_path.parent / str(name)
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise KbError("no_pdf", f"{note_path.parent.name} has no PDF (x-kb-file: {name})")
    return pdf


def plan_sync(vault: Vault, note_path: Path) -> Plan:
    """Copy the sidecar into the source folder and refresh the note's highlight block.

    A sync is a trivial edit in OKF terms (section 5.2): it does not change
    `generated.at`."""
    note_path = vault.confine(note_path)
    pdf = source_pdf(note_path)
    sidecar = find_sidecar(vault, pdf)
    local = note_path.parent / SIDECAR_NAME
    plan = Plan("pdf-sync")
    if sidecar is not None:
        raw = sidecar.read_bytes()
        plan.add(vault, local, raw, note="copied from Lumiere")
    elif local.is_file():
        raw = local.read_bytes()
    else:
        plan.messages.append(
            f"no Lumiere annotations found for {vault.rel(pdf)}; open it in Lumiere and highlight, then sync again"
        )
        return plan
    try:
        highlights = parse_sidecar(json.loads(raw.decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KbError("bad_sidecar", f"{sidecar or local}: {exc}") from None
    note = read_note(note_path)
    block = render_block(highlights, pdf.name)
    body = splice(note.body, block)
    text = note.text[: note.body_offset] + body
    text = yamlish.set_key(text, "x-kb-annotations-sha256", sha256_bytes(raw)) if note.frontmatter[0] is not None else text
    plan.add(vault, note_path, text)
    plan.messages.append(f"{len(highlights)} highlight(s) on {vault.rel(note_path)}")
    if plan.changes:
        plan.log_entry = f"**Highlights**: synced {len(highlights)} from Lumiere into [{note.title}]({vault.rel(note_path)})"
    return plan


def sidecar_state(vault: Vault, note_path: Path) -> str | None:
    """For lint: 'unsynced' when Lumiere has annotations newer than the note's copy."""
    try:
        pdf = source_pdf(note_path)
    except KbError:
        return None
    sidecar = find_sidecar(vault, pdf)
    if sidecar is None:
        return None
    note = read_note(note_path)
    if note.meta.get("x-kb-annotations-sha256") != sha256_file(sidecar):
        return "unsynced"
    return None
