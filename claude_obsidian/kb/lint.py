"""`kb lint`: OKF 0.3 conformance first, then the kb conventions (design section 6.1).

Every rule has a stable id (`okf/...`, `links/...`, `kb/...`, `index/...`,
`content/...`, `diagrams/...`, `claims/...`) and a severity:

* error: the bundle is not OKF-conformant, or kb data is wrong (a source
  file whose bytes no longer match the hash in its note).
* warning: worth fixing, never blocks a consumer (OKF 11.2 says broken links,
  missing indexes and unknown keys must be accepted).
* info: state the reader may want, such as a stale claim.

`kb lint` exits 1 on errors, and on warnings with `--strict`. Rules can be
turned off in `kb.json` `lint.disable`. Lint never reads or edits `.raw/` or
any other dot folder, and never writes.
"""
from __future__ import annotations

import json
import os
import posixpath
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import indexer, okflog, templates
from .core import Vault, case_insensitive_match, exact_case_exists, iter_bundle_files, sha256_file
from .notes import RESERVED, Note, heading_matches, read_note

# Files kb itself writes that are Markdown but are not meant to be concepts.
NOT_CONCEPT_NAMES = {"source.extract.md", "source.md", "README.md", "AGENTS.md", "CLAUDE.md", "SKILL.md", "CHANGELOG.md"}
LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"
STATUSES = {"draft", "stable", "deprecated"}


@dataclass
class Problem:
    rule: str
    severity: str  # error | warning | info
    path: str
    line: int
    message: str

    def text(self) -> str:
        return f"{self.path}:{self.line}: {self.severity} {self.rule} {self.message}"


def parse_instant(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        if "T" in text:
            return None  # an instant needs an offset; a bare local time is ambiguous
        parsed = parsed.replace(tzinfo=timezone.utc)  # a date means its UTC midnight
    return parsed


def as_list(value: Any) -> list[Any]:
    """OKF 11.2: null, empty and missing are the same; one item is a list of one."""
    if value is None or value == "" or value == []:
        return []
    return value if isinstance(value, list) else [value]


def is_lfs_pointer(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(len(LFS_POINTER)) == LFS_POINTER
    except OSError:
        return False


def lfs_oid(path: Path) -> str | None:
    """The sha256 a Git LFS pointer names: the same hash kb records at capture."""
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("oid sha256:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        return None
    return None


class Linter:
    def __init__(self, vault: Vault, *, require_content: bool = False, now: datetime | None = None) -> None:
        self.vault = vault
        self.require_content = require_content
        self.now = now or datetime.now(timezone.utc)
        self.disabled = set(vault.config.get("lint", {}).get("disable", []) or [])
        self.problems: list[Problem] = []
        self._notes: dict[Path, Note] = {}

    # ------------------------------------------------------------------ helpers
    def add(self, rule: str, severity: str, path: Path, message: str, line: int = 1) -> None:
        if rule in self.disabled or rule.split("/")[0] + "/*" in self.disabled:
            return
        try:
            rel = self.vault.rel(path)
        except ValueError:
            rel = str(path)
        self.problems.append(Problem(rule, severity, rel, line, message))

    def note(self, path: Path) -> Note:
        if path not in self._notes:
            self._notes[path] = read_note(path)
        return self._notes[path]

    # ------------------------------------------------------------------ run
    def run(self) -> list[Problem]:
        files = list(iter_bundle_files(self.vault))
        self.check_root_index()
        self.check_case_collisions(files)
        for path in files:
            if path.name == "index.md":
                self.check_index_file(path)
            elif path.name == "log.md":
                self.check_log_file(path)
            else:
                self.check_markdown(path)
        self.check_indexes()
        self.check_mocs(files)
        self.check_source_folders()
        self.check_diagrams()
        self.problems.sort(key=lambda p: (p.path, p.line, p.rule))
        return self.problems

    # ------------------------------------------------------------------ OKF reserved files
    def check_root_index(self) -> None:
        root = self.vault.bundle / "index.md"
        if not root.is_file():
            self.add("okf/root-index", "warning", root, "the bundle has no root index.md with okf_version (OKF 8.1 SHOULD)")
            return
        note = self.note(root)
        meta, error = note.frontmatter
        if error:
            self.frontmatter_error(root, error)
            return
        version = (meta or {}).get("okf_version")
        if version is None:
            self.add("okf/root-index", "warning", root, 'root index.md frontmatter has no okf_version: "0.3"')
        elif not isinstance(version, str):
            self.add("okf/root-index", "warning", root, "okf_version should be a quoted string (OKF 8.1)")

    def check_index_file(self, path: Path) -> None:
        note = self.note(path)
        meta, error = note.frontmatter
        if path.parent != self.vault.bundle and note._split[0] is not None:
            self.add("okf/index-frontmatter", "error", path, "an index.md below the bundle root has no frontmatter (OKF 8)")
        elif error:
            self.frontmatter_error(path, error)
        if not note.headings:
            self.add("okf/index-sections", "warning", path, "index.md groups entries under at least one heading (OKF 8)")
        self.check_links(path, note)

    def check_log_file(self, path: Path) -> None:
        text = self.note(path).text
        for rule, message in okflog.check_log(text):
            self.add(rule, "error" if rule in {"okf/log-frontmatter", "okf/log-heading"} else "warning", path, message)

    def frontmatter_error(self, path: Path, error: str) -> None:
        kind, _, detail = error.partition(": ")
        if kind == "unsupported":
            self.add("kb/frontmatter-unsupported", "warning", path, f"kb's YAML reader cannot check this frontmatter: {detail}")
        else:
            self.add("okf/frontmatter-invalid", "error", path, f"frontmatter is not a YAML mapping: {detail}")

    # ------------------------------------------------------------------ concepts
    def check_markdown(self, path: Path) -> None:
        note = self.note(path)
        meta, error = note.frontmatter
        if error:
            self.frontmatter_error(path, error)
            return
        if path.name in NOT_CONCEPT_NAMES or self.in_agent_skill(path):
            return
        if not note.is_concept:
            self.add("okf/not-concept", "warning", path, "Markdown without frontmatter `type` is not a concept (OKF 3.2); add a type")
            self.check_links(path, note)
            return
        self.check_families(path, note, meta or {})
        self.check_required(path, note, meta or {})
        self.check_links(path, note)
        self.check_footnotes(path, note, meta or {})

    def in_agent_skill(self, path: Path) -> bool:
        try:
            path.relative_to(self.vault.folder("agent"))
            return True
        except ValueError:
            return False

    def check_families(self, path: Path, note: Note, meta: dict[str, Any]) -> None:
        for i, entry in enumerate(as_list(meta.get("sources"))):
            if not isinstance(entry, dict) or not entry.get("resource"):
                self.add("okf/source-resource", "warning", path, f"sources[{i}] has no resource and is ignored (OKF 5.1)")
        ids = [e.get("id") for e in as_list(meta.get("sources")) if isinstance(e, dict) and e.get("id")]
        for dup in sorted({i for i in ids if ids.count(i) > 1}):
            self.add("okf/source-id-duplicate", "warning", path, f"source id {dup!r} is used twice")
        generated = meta.get("generated")
        if generated not in (None, "", []):
            if not isinstance(generated, dict) or not generated.get("by"):
                self.add("okf/generated", "warning", path, "generated needs `by` (OKF 5.2)")
            elif generated.get("at") is not None and parse_instant(generated.get("at")) is None:
                self.add("okf/generated", "warning", path, "generated.at is not a timestamp")
        for i, event in enumerate(as_list(meta.get("verified"))):
            if not isinstance(event, dict) or not event.get("by") or not event.get("at"):
                self.add("okf/verified", "warning", path, f"verified[{i}] needs by and at and is ignored (OKF 5.2)")
        status = meta.get("status")
        if status not in (None, "") and status not in STATUSES:
            self.add("okf/status", "warning", path, f"status {status!r} is not draft, stable or deprecated (OKF 5.4)")
        if meta.get("superseded_by") and status != "deprecated":
            self.add("okf/superseded-by", "warning", path, "superseded_by means something only with status: deprecated")
        stale = meta.get("stale_after")
        if stale not in (None, ""):
            when = parse_instant(stale)
            if when is None:
                self.add("okf/stale-after", "warning", path, f"stale_after {stale!r} is not an instant; treated as stale (OKF 5.5)")
            elif when <= self.now:
                self.add("claims/stale", "info", path, f"stale since {stale}: recheck the claims (`kb recheck`)")
        for key in ("resource", "superseded_by"):
            value = meta.get(key)
            if isinstance(value, str) and value and "://" not in value:
                self.check_target(path, note, value, 1, field=key)

    def check_required(self, path: Path, note: Note, meta: dict[str, Any]) -> None:
        spec = templates.TYPES.get(note.type or "")
        if not spec:
            return
        for key in spec.get("required", []):
            if key not in meta:
                self.add("kb/required-field", "warning", path, f"a {note.type} note has `{key}`")

    # ------------------------------------------------------------------ links
    def check_links(self, path: Path, note: Note) -> None:
        for link in note.links:
            line = note.line_of(link.offset)
            if link.kind == "wikilink":
                self.add(
                    "links/wikilink",
                    "warning",
                    path,
                    f"[[{link.target}]] is not a link in OKF (6.1); use [text](relative/path.md)",
                    line,
                )
                continue
            if link.external:
                continue
            raw = link.target.strip()
            if raw.startswith("<") and raw.endswith(">"):
                raw = raw[1:-1]
            if any(ch in raw for ch in " \t"):
                self.add("okf/link-encoding", "error", path, f"link target {raw!r} has a space; percent-encode it (OKF 6)", line)
                continue
            self.check_target(path, note, raw, line)

    def check_target(self, path: Path, note: Note, raw: str, line: int, field: str | None = None) -> None:
        from urllib.parse import unquote

        target, _, fragment = raw.partition("#")
        target = unquote(target)
        bundle = self.vault.bundle
        what = f"`{field}`" if field else "link"
        if not target:
            if fragment and not field and not heading_matches(note, fragment):
                self.add("links/fragment", "warning", path, f"no heading matches #{fragment}", line)
            return
        if target.startswith("/"):
            resolved = posixpath.normpath(target.lstrip("/"))
            if self.vault.bundle != self.vault.root:
                self.add("links/root-relative", "info", path, f"{raw} resolves from the bundle root, not the vault root", line)
        else:
            base = path.parent.relative_to(bundle).as_posix()
            resolved = posixpath.normpath(posixpath.join(base, target))
        if resolved == ".." or resolved.startswith("../"):
            self.add("links/outside-bundle", "error", path, f"{what} {raw} leaves the bundle; consumers must not read it (OKF 6)", line)
            return
        if any(part.startswith(".") for part in resolved.split("/") if part not in (".", "")):
            self.add("links/hidden-target", "warning", path, f"{what} {raw} points into a dot folder, which is not part of the bundle", line)
            return
        full = bundle / resolved if resolved != "." else bundle
        if not full.exists() and case_insensitive_match(full, bundle) is not None:
            # Same answer on case-sensitive file systems (Linux) as on Windows and macOS.
            self.add("links/case", "warning", path, f"{what} {raw} differs in case from the file on disk; paths are case-sensitive (OKF 6)", line)
            return
        if not full.exists():
            self.add("links/broken", "warning", path, f"{what} target {raw} does not exist (allowed by OKF; may be knowledge not yet written)", line)
            return
        if not exact_case_exists(full, bundle):
            self.add("links/case", "warning", path, f"{what} {raw} differs in case from the file on disk; paths are case-sensitive (OKF 6)", line)
            return
        if fragment and full.is_file() and full.suffix == ".md" and not heading_matches(self.note(full), fragment):
            self.add("links/fragment", "warning", path, f"no heading in {resolved} matches #{fragment}", line)

    def check_footnotes(self, path: Path, note: Note, meta: dict[str, Any]) -> None:
        defs = set(note.footnote_defs)
        ids = {str(e.get("id")) for e in as_list(meta.get("sources")) if isinstance(e, dict) and e.get("id")}
        for label in sorted(set(note.footnote_refs)):
            if label not in defs:
                self.add("content/footnote-undefined", "warning", path, f"[^{label}] has no definition, so it does not render")
            if ids and label not in ids:
                self.add(
                    "claims/unattributed",
                    "info",
                    path,
                    f"[^{label}] matches no sources[].id, so the claim is not attributed (OKF 5.1)",
                )

    def check_case_collisions(self, files: list[Path]) -> None:
        seen: dict[str, list[Path]] = defaultdict(list)
        for current, dirs, names in os.walk(self.vault.bundle):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in dirs + names:
                full = Path(current) / name
                seen[self.vault.rel(full).lower()].append(full)
        for group in seen.values():
            if len(group) > 1:
                self.add("okf/case-collision", "warning", group[0], "paths differ only by case: " + ", ".join(self.vault.rel(p) for p in group))

    # ------------------------------------------------------------------ kb conventions
    def check_indexes(self) -> None:
        expected = indexer.expected_indexes(self.vault)
        for path, content in expected.items():
            if path.parent != self.vault.bundle and path.exists() and not indexer.is_generated(path):
                continue  # hand-written index: kb leaves it alone
            if not path.exists():
                self.add("index/missing", "warning", path, "no index.md here; run `kb index`")
            elif path.read_text(encoding="utf-8") != content:
                self.add("index/stale", "warning", path, "index.md is out of date; run `kb index`")

    def check_mocs(self, files: list[Path]) -> None:
        """Notes are reached through MOCs (design D5): warn on a Note no MOC links to,
        and on a typed note left in the inbox."""
        from urllib.parse import unquote

        linked: set[Path] = set()
        notes_dir = self.vault.folder("notes")
        inbox = self.vault.folder("inbox")
        for path in files:
            note = self.note(path)
            if note.type != "MOC":
                continue
            for link in note.links:
                if link.kind != "markdown" or link.external:
                    continue
                target = unquote(link.target.partition("#")[0])
                if not target:
                    continue
                base = self.vault.bundle if target.startswith("/") else path.parent
                linked.add((base / target.lstrip("/")).resolve())
        for path in files:
            note = self.note(path)
            if path.name in RESERVED:
                continue
            try:
                path.relative_to(inbox)
                if note.is_concept:
                    self.add("kb/inbox-typed", "info", path, "a typed note is still in the inbox; file it with `kb new` or move it")
                continue
            except ValueError:
                pass
            if note.type == "Note" and path.resolve() not in linked:
                try:
                    path.relative_to(notes_dir)
                except ValueError:
                    continue
                self.add("kb/orphan-note", "info", path, "no MOC links to this note yet")

    def check_source_folders(self) -> None:
        sources = self.vault.folder("sources")
        if not sources.is_dir():
            return
        from . import annotations

        for folder in sorted(p for p in sources.iterdir() if p.is_dir() and not p.name.startswith(".")):
            note_path = folder / f"{folder.name}.md"
            if not note_path.is_file():
                self.add("kb/source-note", "warning", folder, f"a source folder has its note as {folder.name}/{folder.name}.md")
                continue
            meta = self.note(note_path).meta
            name = meta.get("x-kb-file")
            if not name:
                continue
            payload = folder / str(name)
            if not payload.is_file():
                self.add("kb/source-file", "error", note_path, f"x-kb-file {name} is missing from the folder")
                continue
            digest = meta.get("x-kb-sha256")
            if is_lfs_pointer(payload):
                oid = lfs_oid(payload)
                if digest and oid and oid != digest:
                    self.add("kb/source-hash", "error", note_path, f"the Git LFS pointer for {name} names other bytes than x-kb-sha256")
                self.add(
                    "content/lfs-pointer",
                    "error" if self.require_content else "info",
                    payload,
                    "this is a Git LFS pointer; run `git lfs pull` to read it",
                )
                continue
            if digest and sha256_file(payload) != digest:
                self.add("kb/source-hash", "error", note_path, f"{name} no longer matches x-kb-sha256; the source changed after capture")
            if payload.suffix.lower() == ".pdf" and annotations.sidecar_state(self.vault, note_path) == "unsynced":
                self.add("kb/highlights-unsynced", "info", note_path, "Lumiere has newer highlights; run `kb pdf sync`")

    def check_diagrams(self) -> None:
        for path in iter_bundle_files(self.vault, ".seecode.json"):
            built = path.with_name(path.name[: -len(".seecode.json")] + ".html")
            if not built.is_file():
                self.add("diagrams/unbuilt", "warning", path, f"no {built.name} next to it; build the interactive page")
            elif built.stat().st_mtime < path.stat().st_mtime:
                self.add("diagrams/outdated", "info", path, f"{built.name} is older than its source; rebuild it")


def lint(vault: Vault, *, require_content: bool = False, now: datetime | None = None) -> list[Problem]:
    return Linter(vault, require_content=require_content, now=now).run()


def summary(problems: list[Problem]) -> dict[str, Any]:
    counts = {"error": 0, "warning": 0, "info": 0}
    for p in problems:
        counts[p.severity] = counts.get(p.severity, 0) + 1
    return {"counts": counts, "problems": [asdict(p) for p in problems]}


def exit_code(problems: list[Problem], strict: bool = False) -> int:
    if any(p.severity == "error" for p in problems):
        return 1
    if strict and any(p.severity == "warning" for p in problems):
        return 1
    return 0


def to_json(problems: list[Problem]) -> str:
    return json.dumps(summary(problems), indent=2, ensure_ascii=False)
