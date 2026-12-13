"""Note types and their templates (design section 4.2).

Templates ship with the plugin so that no template carrying a `type` sits in
the bundle. A vault can override one with `templates/<Type>.md.tmpl`: the
`.tmpl` suffix makes it an asset, not a concept (OKF section 3.2).
Placeholders: {{title}}, {{date}}, {{slug}}.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import yamlish
from .core import TOOL_ACTOR, Vault, today, utc_now

# type -> (folder key or None, required kb fields besides OKF, body)
TYPES: dict[str, dict[str, Any]] = {
    "Project": {
        "folder": "projects",
        "required": ["x-kb-project-status", "x-kb-area"],
        "defaults": {"x-kb-project-status": "active", "x-kb-area": ""},
        "body": "# {{title}}\n\n## Goal\n\n## Status\n\n## What's left\n\n## Plan\n",
    },
    "Area": {
        "folder": "areas",
        "required": ["x-kb-review-cadence"],
        "defaults": {"x-kb-review-cadence": "monthly"},
        "body": "# {{title}}\n\n## Standard to keep\n\n## Projects\n",
    },
    "MOC": {
        "folder": "mocs",
        "required": [],
        "defaults": {},
        "body": "# {{title}}\n\n## Start here\n\n## Notes\n\n## Sources\n",
    },
    "Note": {
        "folder": "notes",
        "required": [],
        "defaults": {"x-kb-maturity": "seed"},
        "body": "# {{title}}\n\n## Recall\n",
    },
    "Paper": {
        "folder": "sources",
        "required": ["resource"],
        "defaults": {"x-kb-reading": "queued"},
        "body": (
            "# {{title}}\n\n## Summary\n\n## Key points\n\n"
            "Cite a page inline, then the source: ([p. 3](source.pdf#page=3))[^{{slug}}]\n\n"
            "## Recall\n\n## Highlights\n\n"
            "[^{{slug}}]: {{title}}\n"
        ),
    },
    "Book": {
        "folder": "sources",
        "required": ["resource"],
        "defaults": {"x-kb-reading": "queued"},
        "body": "# {{title}}\n\n## Why read it\n\n## Chapters\n\n## Recall\n\n## Highlights\n",
    },
    "Book Chapter": {
        "folder": None,
        "required": [],
        "defaults": {},
        "body": "# {{title}}\n\nPart of the book: link it here.\n\n## Notes\n\n## Recall\n",
    },
    "Article": {
        "folder": "sources",
        "required": ["resource"],
        "defaults": {"x-kb-reading": "queued"},
        "body": "# {{title}}\n\n## Summary\n\n## Key points\n\n## Recall\n\n[^{{slug}}]: {{title}}\n",
    },
    "Repository": {
        "folder": "notes",
        "required": ["resource", "x-kb-code-path"],
        "defaults": {"x-kb-code-path": ""},
        "body": "# {{title}}\n\n## What it is\n\n## How it is laid out\n",
    },
    "Report": {"folder": None, "required": [], "defaults": {}, "body": "# {{title}}\n"},
    "Skill": {"folder": "agent", "required": ["name", "description"], "defaults": {}, "body": ""},
    "Daily": {
        "folder": "daily",
        "required": [],
        "defaults": {},
        "body": "# {{title}}\n\n## Plan\n\n## Log\n\n## Review\n\n## Reflection\n",
    },
}


def frontmatter_for(
    note_type: str, title: str, extra: dict[str, Any] | None = None, config: dict[str, Any] | None = None
) -> dict[str, Any]:
    meta: dict[str, Any] = {"type": note_type, "title": title, "description": ""}
    meta.update(TYPES.get(note_type, {}).get("defaults", {}))
    meta["x-kb-created"] = today(config).isoformat()
    meta["generated"] = {"by": TOOL_ACTOR, "at": utc_now()}
    if extra:
        meta.update(extra)
    return meta


def body_for(vault: Vault | None, note_type: str, title: str, slug: str) -> str:
    body = TYPES.get(note_type, {}).get("body", "# {{title}}\n")
    if vault is not None:
        override = vault.bundle / "templates" / f"{note_type}.md.tmpl"
        if override.is_file():
            body = override.read_text(encoding="utf-8")
    return (
        body.replace("{{title}}", title)
        .replace("{{date}}", today(vault.config if vault else None).isoformat())
        .replace("{{slug}}", slug)
    )


def render(vault: Vault | None, note_type: str, title: str, slug: str, extra: dict[str, Any] | None = None) -> str:
    meta = frontmatter_for(note_type, title, extra, vault.config if vault else None)
    return "---\n" + yamlish.dump_mapping(meta) + "---\n" + body_for(vault, note_type, title, slug)


def folder_for(vault: Vault, note_type: str) -> Path | None:
    key = TYPES.get(note_type, {}).get("folder")
    return vault.folder(key) if key else None
