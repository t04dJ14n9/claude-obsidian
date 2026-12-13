"""A small, strict YAML 1.2 subset for OKF frontmatter, standard library only.

OKF v0.3 frontmatter must parse as a YAML 1.2 mapping with the core schema.
Python's standard library has no YAML parser, so this module reads the subset
that knowledge-base frontmatter uses in practice:

* block mappings and block sequences, nested by indentation;
* flow mappings ``{ a: 1 }`` and flow sequences ``[a, b]``, nested;
* plain, single-quoted and double-quoted scalars, ``|`` and ``>`` block
  scalars, and ``#`` comments;
* core-schema resolution of null, booleans, integers and floats. Dates stay
  strings, as the core schema leaves them.

Anything outside the subset (anchors, aliases, tags, complex keys, multi-line
plain scalars, documents markers inside the block) raises
:class:`YamlUnsupported`, which callers report as "unsupported", not as
"invalid". Malformed input raises :class:`YamlError`.

Writers never re-serialize a whole block: :func:`set_key` replaces or adds a
single top-level key, so values that ``kb`` did not change keep their bytes,
as OKF section 4 asks.
"""
from __future__ import annotations

import re
from typing import Any

__all__ = [
    "YamlError",
    "YamlUnsupported",
    "loads",
    "dump_value",
    "dump_mapping",
    "split_frontmatter",
    "set_key",
]


class YamlError(ValueError):
    """The text is not valid YAML."""


class YamlUnsupported(YamlError):
    """The text may be valid YAML, but uses a feature outside this subset."""


_NULL = {"", "~", "null", "Null", "NULL"}
_TRUE = {"true", "True", "TRUE"}
_FALSE = {"false", "False", "FALSE"}
_INT = re.compile(r"[-+]?[0-9]+$")
_OCT = re.compile(r"0o[0-7]+$")
_HEX = re.compile(r"0x[0-9a-fA-F]+$")
_FLOAT = re.compile(r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?$")
_INF = re.compile(r"[-+]?\.(?:inf|Inf|INF)$")
_NAN = re.compile(r"\.(?:nan|NaN|NAN)$")
_KEY = re.compile(r"""(?P<key>"(?:\\.|[^"\\])*"|'(?:''|[^'])*'|[^\s#'"\[\]{},:][^:#]*?|[^\s#'"\[\]{},:])\s*:(?:\s+|$)""")


def _resolve_plain(text: str) -> Any:
    if text in _NULL:
        return None
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    if _INT.match(text):
        return int(text)
    if _OCT.match(text):
        return int(text[2:], 8)
    if _HEX.match(text):
        return int(text[2:], 16)
    if _FLOAT.match(text) and any(ch.isdigit() for ch in text):
        return float(text)
    if _INF.match(text):
        return float("-inf") if text.startswith("-") else float("inf")
    if _NAN.match(text):
        return float("nan")
    return text


_ESCAPES = {
    "0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v",
    "f": "\f", "r": "\r", "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\",
    "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
}


def _double_quoted(body: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= len(body):
            raise YamlError("dangling escape in double-quoted scalar")
        code = body[i + 1]
        if code in _ESCAPES:
            out.append(_ESCAPES[code])
            i += 2
            continue
        width = {"x": 2, "u": 4, "U": 8}.get(code)
        if width is None:
            raise YamlError(f"unknown escape \\{code}")
        digits = body[i + 2:i + 2 + width]
        if len(digits) != width or not re.fullmatch(r"[0-9a-fA-F]+", digits):
            raise YamlError(f"bad \\{code} escape")
        out.append(chr(int(digits, 16)))
        i += 2 + width
    return "".join(out)


def _strip_comment(line: str) -> str:
    """Remove a trailing comment outside quotes and return the rest, rstripped."""
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = None
        elif quote == "'":
            if ch == "'":
                if line[i + 1:i + 2] == "'":
                    i += 2
                    continue
                quote = None
        elif ch in "\"'" and (i == 0 or line[i - 1] in " \t[{,:-"):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
        i += 1
    return line.rstrip()


class _Flow:
    """Parser for one flow value: a scalar, a flow mapping or a flow sequence."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def _ws(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in " \t":
            self.pos += 1

    def parse_all(self) -> Any:
        self._ws()
        value = self.value(top=True)
        self._ws()
        if self.pos != len(self.text):
            raise YamlError(f"unexpected text after value: {self.text[self.pos:]!r}")
        return value

    def value(self, *, top: bool = False) -> Any:
        self._ws()
        if self.pos >= len(self.text):
            return None
        ch = self.text[self.pos]
        if ch == "[":
            return self.sequence()
        if ch == "{":
            return self.mapping()
        if ch == '"':
            return self.double()
        if ch == "'":
            return self.single()
        if ch in "&*!|>%@`":
            if ch in "|>" and top:
                raise YamlUnsupported("block scalar indicator in an unexpected place")
            raise YamlUnsupported(f"YAML feature {ch!r} is outside the supported subset")
        return self.plain(top=top)

    def double(self) -> str:
        match = re.compile(r'"((?:\\.|[^"\\])*)"').match(self.text, self.pos)
        if match is None:
            raise YamlError("unterminated double-quoted scalar")
        self.pos = match.end()
        return _double_quoted(match.group(1))

    def single(self) -> str:
        match = re.compile(r"'((?:''|[^'])*)'").match(self.text, self.pos)
        if match is None:
            raise YamlError("unterminated single-quoted scalar")
        self.pos = match.end()
        return match.group(1).replace("''", "'")

    def plain(self, *, top: bool) -> Any:
        stops = "" if top else ",]}"
        start = self.pos
        while self.pos < len(self.text):
            ch = self.text[self.pos]
            if ch in stops:
                break
            if ch == ":" and (self.pos + 1 == len(self.text) or self.text[self.pos + 1] in " \t" + stops):
                break
            self.pos += 1
        raw = self.text[start:self.pos].strip()
        if top and ":" in raw and re.search(r":(\s|$)", raw):
            raise YamlError("a mapping value cannot appear here")
        return _resolve_plain(raw)

    def sequence(self) -> list[Any]:
        self.pos += 1
        items: list[Any] = []
        self._ws()
        if self.text[self.pos:self.pos + 1] == "]":
            self.pos += 1
            return items
        while True:
            self._ws()
            items.append(self.item())
            self._ws()
            if self.pos >= len(self.text):
                raise YamlError("unterminated flow sequence")
            ch = self.text[self.pos]
            self.pos += 1
            if ch == "]":
                return items
            if ch != ",":
                raise YamlError(f"expected , or ] in flow sequence, got {ch!r}")
            self._ws()
            if self.text[self.pos:self.pos + 1] == "]":
                self.pos += 1
                return items

    def item(self) -> Any:
        """A flow sequence entry; a single `key: value` pair becomes a mapping."""
        value = self.value()
        self._ws()
        if self.text[self.pos:self.pos + 1] == ":":
            self.pos += 1
            return {_key(value): self.value()}
        return value

    def mapping(self) -> dict[str, Any]:
        self.pos += 1
        result: dict[str, Any] = {}
        self._ws()
        if self.text[self.pos:self.pos + 1] == "}":
            self.pos += 1
            return result
        while True:
            self._ws()
            key = _key(self.value())
            self._ws()
            if self.text[self.pos:self.pos + 1] == ":":
                self.pos += 1
                value = self.value()
            else:
                value = None
            if key in result:
                raise YamlError(f"duplicate key {key!r}")
            result[key] = value
            self._ws()
            if self.pos >= len(self.text):
                raise YamlError("unterminated flow mapping")
            ch = self.text[self.pos]
            self.pos += 1
            if ch == "}":
                return result
            if ch != ",":
                raise YamlError(f"expected , or }} in flow mapping, got {ch!r}")
            self._ws()
            if self.text[self.pos:self.pos + 1] == "}":
                self.pos += 1
                return result


def _key(value: Any) -> str:
    if isinstance(value, (dict, list)):
        raise YamlUnsupported("complex mapping keys are outside the supported subset")
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _scalar_or_flow(text: str) -> Any:
    text = text.strip()
    if text.startswith(("&", "*", "!")):
        raise YamlUnsupported("anchors, aliases and tags are outside the supported subset")
    return _Flow(text).parse_all()


class _Block:
    def __init__(self, text: str) -> None:
        # Keep raw lines for block scalars; logical lines drop comments.
        self.raw = text.split("\n")
        self.lines: list[tuple[int, int, str]] = []  # (raw index, indent, content)
        for index, line in enumerate(self.raw):
            if "\t" in line[: len(line) - len(line.lstrip(" \t"))]:
                raise YamlError(f"tab used for indentation on line {index + 1}")
            stripped = _strip_comment(line)
            if not stripped.strip():
                continue
            indent = len(stripped) - len(stripped.lstrip(" "))
            content = stripped.strip()
            if content in ("---", "...") and indent == 0:
                raise YamlUnsupported("document markers inside frontmatter")
            self.lines.append((index, indent, content))
        self.i = 0

    def parse(self) -> Any:
        if not self.lines:
            return None
        value = self.node(self.lines[0][1])
        if self.i != len(self.lines):
            raw_index = self.lines[self.i][0]
            raise YamlError(f"unexpected indentation on line {raw_index + 1}")
        return value

    def node(self, indent: int) -> Any:
        _, line_indent, content = self.lines[self.i]
        if line_indent != indent:
            raise YamlError("inconsistent indentation")
        if content == "-" or content.startswith("- "):
            return self.sequence(indent)
        if _KEY.match(content) and not content.startswith(("[", "{", '"', "'")) or (
            content.startswith(('"', "'")) and _KEY.match(content)
        ):
            return self.mapping(indent)
        # A lone scalar or flow value spanning one line.
        self.i += 1
        return _scalar_or_flow(content)

    def block_scalar(self, header: str, parent_indent: int, raw_index: int) -> str:
        match = re.fullmatch(r"([|>])([+-]?)([1-9]?)([+-]?)", header)
        if match is None:
            raise YamlUnsupported(f"block scalar header {header!r}")
        style = match.group(1)
        chomp = match.group(2) or match.group(4)
        explicit = match.group(3)
        body: list[str] = []
        j = raw_index + 1
        block_indent: int | None = int(explicit) + parent_indent if explicit else None
        while j < len(self.raw):
            line = self.raw[j]
            if line.strip() == "":
                body.append("")
                j += 1
                continue
            indent = len(line) - len(line.lstrip(" "))
            if block_indent is None:
                if indent <= parent_indent:
                    break
                block_indent = indent
            if indent < block_indent:
                break
            body.append(line[block_indent:])
            j += 1
        # Advance logical lines past the consumed raw lines.
        while self.i < len(self.lines) and self.lines[self.i][0] < j:
            self.i += 1
        while body and body[-1] == "" and chomp != "+":
            body.pop()
        if style == "|":
            text = "\n".join(body)
        else:
            paragraphs: list[str] = []
            current: list[str] = []
            for line in body:
                if line == "":
                    paragraphs.append(" ".join(current))
                    current = []
                else:
                    current.append(line)
            paragraphs.append(" ".join(current))
            text = "\n".join(paragraphs)
        if chomp != "-" and text:
            text += "\n"
        return text

    def value_after(self, rest: str, indent: int, raw_index: int) -> Any:
        """The value of `key:` (or a sequence item) whose inline remainder is `rest`."""
        if rest == "":
            if self.i < len(self.lines) and self.lines[self.i][1] > indent:
                return self.node(self.lines[self.i][1])
            if self.i < len(self.lines) and self.lines[self.i][1] == indent and (
                self.lines[self.i][2] == "-" or self.lines[self.i][2].startswith("- ")
            ):
                return self.sequence(indent)
            return None
        if rest[0] in "|>":
            return self.block_scalar(rest, indent, raw_index)
        if self.i < len(self.lines) and self.lines[self.i][1] > indent:
            # A plain scalar continued on following lines is not supported.
            if not rest.startswith(("[", "{")):
                raise YamlUnsupported("multi-line plain or quoted scalars are outside the supported subset")
            # Multi-line flow collection: join lines until balanced.
            parts = [rest]
            while self.i < len(self.lines) and self.lines[self.i][1] > indent:
                parts.append(self.lines[self.i][2])
                self.i += 1
            return _scalar_or_flow(" ".join(parts))
        return _scalar_or_flow(rest)

    def mapping(self, indent: int) -> dict[str, Any]:
        result: dict[str, Any] = {}
        while self.i < len(self.lines):
            raw_index, line_indent, content = self.lines[self.i]
            if line_indent < indent:
                break
            if line_indent > indent:
                raise YamlError(f"unexpected indentation on line {raw_index + 1}")
            if content.startswith("- "):
                break
            match = _KEY.match(content)
            if match is None:
                if content.startswith("? "):
                    raise YamlUnsupported("complex mapping keys are outside the supported subset")
                raise YamlError(f"expected 'key: value' on line {raw_index + 1}")
            key_text = match.group("key").strip()
            if key_text.startswith('"'):
                key = _double_quoted(key_text[1:-1])
            elif key_text.startswith("'"):
                key = key_text[1:-1].replace("''", "'")
            else:
                if key_text.startswith(("&", "*", "!")):
                    raise YamlUnsupported("anchors, aliases and tags are outside the supported subset")
                key = key_text
            if key in result:
                raise YamlError(f"duplicate key {key!r} on line {raw_index + 1}")
            self.i += 1
            result[key] = self.value_after(content[match.end():].strip(), indent, raw_index)
        return result

    def sequence(self, indent: int) -> list[Any]:
        items: list[Any] = []
        while self.i < len(self.lines):
            raw_index, line_indent, content = self.lines[self.i]
            if line_indent != indent or not (content == "-" or content.startswith("- ")):
                if line_indent > indent:
                    raise YamlError(f"unexpected indentation on line {raw_index + 1}")
                break
            rest = content[1:].lstrip(" ")
            if rest == "":
                self.i += 1
                items.append(self.value_after("", indent, raw_index))
                continue
            item_indent = indent + (len(content) - len(rest))
            if _KEY.match(rest) and not rest.startswith(("[", "{")):
                # Mapping item: re-read this line as a mapping at the item's column.
                self.lines[self.i] = (raw_index, item_indent, rest)
                items.append(self.mapping(item_indent))
                continue
            if rest.startswith("- "):
                self.lines[self.i] = (raw_index, item_indent, rest)
                items.append(self.sequence(item_indent))
                continue
            self.i += 1
            items.append(self.value_after(rest, indent, raw_index))
        return items


def loads(text: str) -> Any:
    """Parse a YAML document in the supported subset."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]
    return _Block(text).parse()


# --------------------------------------------------------------------------- frontmatter

_FENCE = re.compile(r"---[ \t]*\r?$")


def split_frontmatter(text: str) -> tuple[str | None, str, int]:
    """Return (frontmatter text or None, body, body offset).

    The file must start with a line that is exactly ``---`` (OKF section 4);
    the block ends at the next line that is exactly ``---``. CRLF is accepted.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines(keepends=True)
    if not lines or not _FENCE.fullmatch(lines[0].rstrip("\n")):
        return None, text, 0
    offset = len(lines[0])
    for index in range(1, len(lines)):
        if _FENCE.fullmatch(lines[index].rstrip("\n")):
            front = "".join(lines[1:index])
            body_offset = offset + len("".join(lines[1:index])) + len(lines[index])
            return front, text[body_offset:], body_offset
    return None, text, 0


# --------------------------------------------------------------------------- writing

_PLAIN_SAFE = re.compile(r"[A-Za-z0-9_./][A-Za-z0-9 _./()+-]*")


def _needs_quotes(value: str) -> bool:
    if value == "" or value != value.strip():
        return True
    if not _PLAIN_SAFE.fullmatch(value):
        return True
    return not isinstance(_resolve_plain(value), str)


def dump_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value)
    if not _needs_quotes(text):
        return text
    escaped = (
        text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    )
    return f'"{escaped}"'


def dump_value(value: Any) -> str:
    """One-line flow form of a value (used for new keys and list items)."""
    if isinstance(value, dict):
        inner = ", ".join(f"{dump_scalar(str(k))}: {dump_value(v)}" for k, v in value.items())
        return "{ " + inner + " }" if inner else "{}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(dump_value(v) for v in value) + "]"
    return dump_scalar(value)


def dump_mapping(mapping: dict[str, Any]) -> str:
    """Block form for a new frontmatter mapping; lists of mappings go one per line."""
    lines: list[str] = []
    for key, value in mapping.items():
        lines.extend(_dump_entry(key, value))
    return "\n".join(lines) + ("\n" if lines else "")


_DATE_LIKE = re.compile(r"^\d{4}-\d{2}-\d{2}")
TEXT_KEYS = {"title", "description", "name"}


def _dump_entry(key: str, value: Any) -> list[str]:
    head = f"{dump_scalar(key)}:"
    if key in TEXT_KEYS and isinstance(value, str) and _DATE_LIKE.match(value):
        # YAML 1.1 readers (and Obsidian) would read a bare date as a date, not text.
        return [f'{head} "{value}"']
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        return [head] + [f"  - {dump_value(v)}" for v in value]
    if isinstance(value, list) and not value:
        return [f"{head} []"]
    return [f"{head} {dump_value(value)}"]


def set_key(text: str, key: str, value: Any) -> str:
    """Replace or add one top-level frontmatter key, leaving every other byte as is.

    ``text`` is a whole Markdown file. A file without frontmatter gets one.
    """
    newline = "\r\n" if "\r\n" in text[:200] else "\n"
    entry = newline.join(_dump_entry(key, value)) + newline
    front, body, _ = split_frontmatter(text)
    if front is None:
        return f"---{newline}{entry}---{newline}{text}"
    head_len = len(text) - len(body)
    head = text[:head_len]
    lines = head.splitlines(keepends=True)
    # lines[0] is '---', lines[-1] is '---'.
    inner = lines[1:-1]
    key_re = re.compile(r"(?:\"" + re.escape(key) + r"\"|'" + re.escape(key) + r"'|" + re.escape(key) + r")\s*:(?:\s|$)")
    start = None
    for index, line in enumerate(inner):
        if not line.startswith((" ", "\t", "-", "#")) and key_re.match(line):
            start = index
            break
    if start is None:
        inner.append(entry)
    else:
        end = start + 1
        while end < len(inner) and (inner[end].startswith((" ", "\t", "- ")) or inner[end].strip() == ""):
            if inner[end].strip() == "" and (end + 1 >= len(inner) or not inner[end + 1].startswith((" ", "\t", "- "))):
                break
            end += 1
        inner[start:end] = [entry]
    return lines[0] + "".join(inner) + lines[-1] + body
