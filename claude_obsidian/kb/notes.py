"""Reading notes: frontmatter, links, footnotes and headings, tolerantly (OKF 11.2)."""
from __future__ import annotations

import dataclasses
import re
from functools import cached_property
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from ..markdown_links import iter_markdown_links, iter_wikilinks, mask_protected_regions
from . import yamlish

RESERVED = {"index.md", "log.md"}
_FOOTNOTE_DEF = re.compile(r"^\[\^([^\]\s]+)\]:", re.MULTILINE)
_FOOTNOTE_REF = re.compile(r"\[\^([^\]\s]+)\](?!:)")
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$", re.MULTILINE)
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


@dataclasses.dataclass
class Link:
    target: str  # raw destination, percent-encoded as written
    offset: int
    embed: bool
    kind: str  # "markdown" or "wikilink"

    @property
    def external(self) -> bool:
        return bool(_SCHEME.match(self.target))

    def split(self) -> tuple[str, str]:
        """Path part (decoded) and fragment (without '#')."""
        path, _, fragment = self.target.partition("#")
        return unquote(path), fragment


@dataclasses.dataclass
class Note:
    path: Path
    text: str

    @cached_property
    def _split(self) -> tuple[str | None, str, int]:
        return yamlish.split_frontmatter(self.text)

    @property
    def body(self) -> str:
        return self._split[1]

    @property
    def body_offset(self) -> int:
        return self._split[2]

    @cached_property
    def frontmatter(self) -> tuple[dict[str, Any] | None, str | None]:
        """(mapping or None, error code or None). Error codes: invalid, unsupported, not_mapping."""
        raw = self._split[0]
        if raw is None:
            return None, None
        try:
            value = yamlish.loads(raw)
        except yamlish.YamlUnsupported as exc:
            return None, f"unsupported: {exc}"
        except yamlish.YamlError as exc:
            return None, f"invalid: {exc}"
        if value is None:
            return {}, None
        if not isinstance(value, dict):
            return None, "not_mapping: frontmatter must be a YAML mapping"
        return value, None

    @property
    def meta(self) -> dict[str, Any]:
        return self.frontmatter[0] or {}

    @property
    def type(self) -> str | None:
        value = self.meta.get("type")
        return value if isinstance(value, str) and value.strip() else None

    @property
    def is_concept(self) -> bool:
        return self.path.name not in RESERVED and self.type is not None

    @property
    def title(self) -> str:
        value = self.meta.get("title")
        if isinstance(value, str) and value.strip():
            return value.strip()
        for match in _HEADING.finditer(self.body):
            if len(match.group(1)) == 1:
                return match.group(2).strip()
        return self.path.stem

    @property
    def description(self) -> str:
        value = self.meta.get("description")
        return value.strip() if isinstance(value, str) else ""

    @cached_property
    def masked_body(self) -> str:
        return mask_protected_regions(self.body)

    @cached_property
    def links(self) -> list[Link]:
        found: list[Link] = []
        masked = self.masked_body
        for link in iter_markdown_links(masked):
            found.append(Link(link.destination, self.body_offset + link.start, link.embed, "markdown"))
        for match in iter_wikilinks(masked):
            found.append(Link(match.group("body"), self.body_offset + match.start(), bool(match.group("embed")), "wikilink"))
        found.sort(key=lambda link: link.offset)
        return found

    @cached_property
    def footnote_refs(self) -> list[str]:
        masked = _FOOTNOTE_DEF.sub(lambda m: " " * len(m.group(0)), self.masked_body)
        return [m.group(1) for m in _FOOTNOTE_REF.finditer(masked)]

    @cached_property
    def footnote_defs(self) -> list[str]:
        return [m.group(1) for m in _FOOTNOTE_DEF.finditer(self.masked_body)]

    @cached_property
    def headings(self) -> list[tuple[int, str]]:
        masked = self.masked_body
        return [(len(m.group(1)), m.group(2).strip()) for m in _HEADING.finditer(masked)]

    def has_heading(self, text: str, level: int | None = None) -> bool:
        return any(
            heading.lower() == text.lower() and (level is None or lvl == level)
            for lvl, heading in self.headings
        )

    def line_of(self, offset: int) -> int:
        return self.text.count("\n", 0, offset) + 1


def read_note(path: Path) -> Note:
    data = path.read_bytes()
    text = data.decode("utf-8", errors="replace")
    return Note(path, text)


def github_slug(heading: str) -> str:
    """GitHub's heading anchor: lowercase, drop punctuation, spaces to hyphens."""
    text = re.sub(r"[`*_~]", "", heading).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE)
    return text.replace(" ", "-")


def heading_matches(note: Note, fragment: str) -> bool:
    """A fragment matches a heading as GitHub/VS Code slugs it or as Obsidian writes it."""
    wanted = unquote(fragment)
    for _, heading in note.headings:
        if github_slug(heading) == wanted.lower() or heading == wanted:
            return True
    return False


# Kept literal in link paths; everything else (spaces, '#', '%', '(' and ')') is encoded.
_LINK_SAFE = "/._-~!$&'*+,;=:@"


def encode_link_path(rel: str) -> str:
    """Percent-encode a relative path for a Markdown link destination (OKF section 6)."""
    return quote(rel, safe=_LINK_SAFE)


def relative_link(from_file: Path, to_path: Path) -> str:
    """A relative, percent-encoded link from one file to another path."""
    import os

    rel = os.path.relpath(to_path, from_file.parent).replace("\\", "/")
    return encode_link_path(rel)


def is_url(value: str) -> bool:
    parts = urlsplit(value)
    return parts.scheme in {"http", "https"} and bool(parts.netloc)
