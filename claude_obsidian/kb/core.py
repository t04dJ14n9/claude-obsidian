"""Vault discovery, configuration, path confinement and the Git-backed write model.

The write model replaces claude-obsidian's transaction engine with four small
mechanisms, and leaves history, review and rollback to Git:

1. **Plan, then apply.** Every write command builds a :class:`Plan` (the exact
   files it would create or replace, with their new bytes). ``--dry-run``
   prints it with a ``plan_sha256``; ``--expect-plan SHA`` applies only that
   plan, so a reviewed plan is the one that runs.
2. **One writer at a time.** ``.kb/lock`` is created with ``O_EXCL``; a second
   writer fails fast instead of interleaving.
3. **Crash detection.** ``.kb/pending.json`` names the files of a multi-file
   apply until it finishes; ``kb doctor`` reports a leftover marker and
   ``git status`` shows exactly what was written.
4. **Per-file atomic replace with a hash precondition.** Each file is written
   to a temporary sibling, flushed, and moved into place with
   :func:`os.replace` after re-checking that the target still has the bytes
   the plan was made from. Creates refuse an existing file.

Nothing here is POSIX-only: no directory descriptors, no ``fcntl``. Windows
gets a short retry when another process briefly holds a file open.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator

KB_VERSION = "0.1.0"
TOOL_ACTOR = f"kb/{KB_VERSION}"
CONFIG_NAME = "kb.json"
POINTER_NAME = ".kb.json"
STATE_DIR = ".kb"

DEFAULT_CONFIG: dict[str, Any] = {
    "schema": "kb.config.v1",
    "bundle": ".",
    "title": "Knowledge base",
    "description": "",
    "license": "LicenseRef-private",
    "human": "",
    "timezone": "",
    "folders": {
        "projects": "projects",
        "areas": "areas",
        "resources": "resources",
        "archives": "archives",
        "mocs": "resources/mocs",
        "notes": "resources/notes",
        "sources": "resources/sources",
        "daily": "daily",
        "inbox": "inbox",
        "agent": "agent",
    },
    "index": {"skip": ["daily", "inbox"]},
    "annotations": {"folder": ".lumiere/pdf-annotations"},
    "extractors": {},
    "network": {"allowed_hosts": []},
    "review": {"daily_limit": 5, "desired_retention": 0.9, "weights": None},
    "lint": {"disable": []},
}


class KbError(Exception):
    """A user-facing failure with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def today(config: dict[str, Any] | None = None) -> date:
    """The local calendar day, in the configured time zone when one is set."""
    zone = (config or {}).get("timezone") or ""
    if zone:
        try:
            from zoneinfo import ZoneInfo

            return datetime.now(ZoneInfo(zone)).date()
        except Exception:  # unknown zone or no tz database (Windows without tzdata)
            pass
    return date.today()


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


# --------------------------------------------------------------------------- slugs and names

_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
SLUG_MAX = 80


def slugify(text: str, *, max_length: int = SLUG_MAX) -> str:
    """Lowercase ASCII slug, safe as a file or folder name on every platform."""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9.]+", "-", ascii_text).strip("-.")
    slug = re.sub(r"-{2,}", "-", slug)
    if len(slug) > max_length:
        slug = slug[:max_length].rstrip("-.")
    if not slug:
        slug = "untitled"
    if slug.split(".")[0] in _WINDOWS_RESERVED:
        slug = f"{slug}-note"
    return slug


def check_portable_name(name: str) -> str | None:
    """Why a path segment is not portable, or None."""
    if name in ("", ".", ".."):
        return "empty or dot segment"
    if re.search(r'[<>:"\\|?*\x00-\x1f]', name):
        return "character not allowed on Windows"
    if name.endswith((" ", ".")):
        return "trailing space or dot is not allowed on Windows"
    if name.split(".")[0].lower() in _WINDOWS_RESERVED:
        return "reserved device name on Windows"
    return None


# --------------------------------------------------------------------------- vault

@dataclasses.dataclass
class Vault:
    root: Path
    config: dict[str, Any]

    @property
    def bundle(self) -> Path:
        return (self.root / self.config.get("bundle", ".")).resolve()

    def folder(self, name: str) -> Path:
        return self.bundle / self.config["folders"][name]

    def rel(self, path: Path) -> str:
        """Bundle-relative POSIX path."""
        return path.resolve().relative_to(self.bundle).as_posix()

    def vault_rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def confine(self, path: Path) -> Path:
        """Resolve a path and refuse anything that leaves the vault root.

        Symbolic links and Windows junctions resolve to their targets, so a link
        that leaves the vault is refused (design: path confinement, not
        descriptor pinning; acceptable for a single-user vault).
        """
        resolved = path.resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError:
            raise KbError("path_outside_vault", f"{path} is outside the vault {self.root}") from None
        return resolved

    def in_bundle(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.bundle)
            return True
        except ValueError:
            return False


def load_config(root: Path) -> dict[str, Any]:
    path = root / CONFIG_NAME
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise KbError("bad_config", f"{path}: {exc}") from None
        if not isinstance(data, dict):
            raise KbError("bad_config", f"{path}: must be a JSON object")
    config = _merge(DEFAULT_CONFIG, data)
    bundle = PurePosixPath(str(config.get("bundle", ".")))
    if bundle.is_absolute() or ".." in bundle.parts:
        raise KbError("bad_config", f"{path}: bundle must be a relative path inside the vault")
    return config


def find_vault(explicit: str | None = None, start: Path | None = None) -> Vault:
    """Resolve the vault: --vault, then KB_VAULT, then the nearest kb.json or
    .kb.json pointer at or above the current directory."""
    candidate = explicit or os.environ.get("KB_VAULT")
    if candidate:
        root = Path(candidate).expanduser().resolve()
        if not (root / CONFIG_NAME).is_file():
            raise KbError("no_vault", f"{root} has no {CONFIG_NAME}; run `kb init {root}` first")
        return Vault(root, load_config(root))
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / CONFIG_NAME).is_file():
            return Vault(folder, load_config(folder))
        pointer = folder / POINTER_NAME
        if pointer.is_file():
            try:
                target = json.loads(pointer.read_text(encoding="utf-8")).get("vault")
            except (OSError, json.JSONDecodeError, AttributeError):
                raise KbError("bad_pointer", f"{pointer} must be JSON with a \"vault\" path") from None
            if not isinstance(target, str) or not target:
                raise KbError("bad_pointer", f"{pointer} must name a \"vault\" path")
            root = (folder / Path(target).expanduser()).resolve()
            if not (root / CONFIG_NAME).is_file():
                raise KbError("no_vault", f"{pointer} points to {root}, which has no {CONFIG_NAME}")
            return Vault(root, load_config(root))
    raise KbError("no_vault", "no kb vault found: pass --vault, set KB_VAULT, or run inside a vault")


# --------------------------------------------------------------------------- scanning

def is_hidden(rel_parts: Iterable[str]) -> bool:
    return any(part.startswith(".") for part in rel_parts)


def iter_bundle_files(vault: Vault, suffix: str | None = ".md") -> Iterator[Path]:
    """Files under the bundle root, skipping dot entries and symlinks (OKF 3.2)."""
    bundle = vault.bundle
    for current, dirs, files in os.walk(bundle):
        here = Path(current)
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and not (here / d).is_symlink()
        )
        for name in sorted(files):
            if name.startswith("."):
                continue
            path = here / name
            if path.is_symlink():
                continue
            if suffix is None or name.endswith(suffix):
                yield path


def exact_case_exists(path: Path, base: Path) -> bool:
    """True only when every segment below `base` exists with exactly this case.

    OKF section 6 says paths are case-sensitive; Windows and macOS file systems
    usually are not, so `Path.exists()` alone would accept a wrong case.
    """
    try:
        rel = path.relative_to(base)
    except ValueError:
        return path.exists()
    current = base
    for part in rel.parts:
        try:
            names = os.listdir(current)
        except OSError:
            return False
        if part not in names:
            return False
        current = current / part
    return True



def case_insensitive_match(path: Path, base: Path) -> Path | None:
    """The on-disk path that equals `path` ignoring case, or None."""
    try:
        rel = path.relative_to(base)
    except ValueError:
        return None
    current = base
    for part in rel.parts:
        try:
            names = os.listdir(current)
        except OSError:
            return None
        if part in names:
            current = current / part
            continue
        folded = [n for n in names if n.casefold() == part.casefold()]
        if len(folded) != 1:
            return None
        current = current / folded[0]
    return current

# --------------------------------------------------------------------------- plans

@dataclasses.dataclass
class Change:
    path: str  # vault-relative POSIX path
    action: str  # "create" or "replace"
    content: bytes
    expected_sha256: str | None  # current bytes' hash for replace, None for create
    note: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "action": self.action,
            "sha256": sha256_bytes(self.content),
            "expected_sha256": self.expected_sha256,
            "bytes": len(self.content),
            **({"note": self.note} if self.note else {}),
        }


@dataclasses.dataclass
class Plan:
    operation: str
    changes: list[Change] = dataclasses.field(default_factory=list)
    log_entry: str | None = None
    messages: list[str] = dataclasses.field(default_factory=list)
    # Folders whose generated index.md is refreshed after the changes land.
    # Indexes are derived from the files on disk, so they are computed after
    # the writes, inside the same lock, and are not part of plan_sha256.
    reindex: list[Path] | None = None
    _logged: bool = False

    def finalize(self, vault: "Vault") -> None:
        """Add the log entry once, so a dry run and the apply report the same plan."""
        if self.log_entry and not self._logged:
            from . import okflog  # local import to avoid a cycle

            okflog.add_entry_to_plan(vault, self, self.log_entry)
            self._logged = True

    def add(self, vault: Vault, path: Path, content: bytes | str, note: str = "") -> None:
        if isinstance(content, str):
            content = content.encode("utf-8")
        target = vault.confine(path)
        rel = vault.vault_rel(target)
        for existing in self.changes:
            if existing.path == rel:
                existing.content = content
                return
        if target.exists():
            current = target.read_bytes()
            if current == content:
                return  # nothing to do
            self.changes.append(Change(rel, "replace", content, sha256_bytes(current), note))
        else:
            self.changes.append(Change(rel, "create", content, None, note))

    def add_create(self, vault: Vault, path: Path, content: bytes | str, note: str = "") -> None:
        target = vault.confine(path)
        if target.exists():
            raise KbError("exists", f"{vault.vault_rel(target)} already exists; captures are create-only")
        self.add(vault, target, content, note)

    def digest(self) -> str:
        payload = json.dumps(
            {
                "operation": self.operation,
                "log": self.log_entry,
                "changes": [c.summary() for c in self.changes],
            },
            sort_keys=True,
        ).encode("utf-8")
        return sha256_bytes(payload)

    def report(self, vault: "Vault | None" = None) -> dict[str, Any]:
        def show(path: Path) -> str:
            if vault is not None and vault.in_bundle(path):
                return vault.rel(path) or "."
            return path.as_posix()

        return {
            "operation": self.operation,
            "plan_sha256": self.digest(),
            "changes": [c.summary() for c in self.changes],
            "log_entry": self.log_entry,
            "messages": self.messages,
            "reindex": None if self.reindex is None else sorted({show(p) for p in self.reindex}),
        }


# --------------------------------------------------------------------------- git

def git(vault: Vault, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(vault.root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def in_git(vault: Vault) -> bool:
    try:
        result = git(vault, "rev-parse", "--is-inside-work-tree", check=False)
    except (OSError, FileNotFoundError):
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


def dirty_paths(vault: Vault, paths: list[str]) -> list[str]:
    if not paths or not in_git(vault):
        return []
    result = git(vault, "status", "--porcelain=v1", "-z", "--untracked-files=no", "--", *paths, check=False)
    dirty: list[str] = []
    for record in result.stdout.split("\0"):
        if len(record) > 3:
            dirty.append(record[3:])
    return dirty


# --------------------------------------------------------------------------- applying

class _Lock:
    def __init__(self, vault: Vault) -> None:
        self.path = vault.root / STATE_DIR / "lock"

    def __enter__(self) -> "_Lock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            raise KbError(
                "locked",
                f"another kb write holds {self.path}; if no kb process is running, delete it",
            ) from None
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "at": utc_now()}, handle)
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def _replace(source: Path, target: Path) -> None:
    for attempt in range(10):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            # Windows: an indexer, antivirus or editor may hold the file briefly.
            if sys.platform != "win32" or attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))


def write_atomic(target: Path, content: bytes, *, expected_sha256: str | None, create: bool) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.kb-{os.getpid()}.tmp")
    with open(temp, "wb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        if create:
            if target.exists():
                raise KbError("exists", f"{target} appeared while the plan ran; nothing was replaced")
        else:
            current = sha256_file(target) if target.exists() else None
            if current != expected_sha256:
                raise KbError(
                    "changed_underneath",
                    f"{target} changed after the plan was made; re-run the command",
                )
        _replace(temp, target)
    finally:
        if temp.exists():
            temp.unlink()


def apply(
    vault: Vault,
    plan: Plan,
    *,
    expect_plan: str | None = None,
    allow_dirty: bool = False,
    commit: bool = False,
) -> dict[str, Any]:
    """Apply a plan: lock, check, write each file atomically, log, optionally commit."""
    plan.finalize(vault)
    report = plan.report(vault)
    if expect_plan and expect_plan != report["plan_sha256"]:
        raise KbError(
            "plan_mismatch",
            f"the plan changed since review (expected {expect_plan}, now {report['plan_sha256']}); re-run with --dry-run",
        )
    if not plan.changes:
        report["applied"] = []
        return report
    paths = [c.path for c in plan.changes]
    # log.md is merged into, not replaced, and generated indexes are derived,
    # so uncommitted edits there are kept and do not block a write.
    guarded = [p for p in paths if PurePosixPath(p).name not in {"log.md", "index.md"}]
    if len(paths) > 1 and not allow_dirty:
        dirty = dirty_paths(vault, guarded)
        if dirty:
            raise KbError(
                "dirty_targets",
                "these files have uncommitted changes; commit or stash them, or pass --allow-dirty: "
                + ", ".join(dirty),
            )
    pending = vault.root / STATE_DIR / "pending.json"
    with _Lock(vault):
        if pending.exists():
            raise KbError(
                "interrupted",
                f"{pending} shows an earlier kb write did not finish; check `git status`, then delete it",
            )
        if len(paths) > 1 or plan.reindex is not None:
            pending.parent.mkdir(parents=True, exist_ok=True)
            pending.write_text(
                json.dumps({"operation": plan.operation, "at": utc_now(), "paths": paths}, indent=2),
                encoding="utf-8",
            )
        applied: list[str] = []
        for change in plan.changes:
            write_atomic(
                vault.root / change.path,
                change.content,
                expected_sha256=change.expected_sha256,
                create=change.action == "create",
            )
            applied.append(change.path)
        if plan.reindex is not None:
            from .indexer import plan_indexes

            for folder in plan.reindex:
                if vault.in_bundle(folder):
                    folder.mkdir(parents=True, exist_ok=True)
            derived = Plan("index")
            plan_indexes(vault, derived, plan.reindex)
            for change in derived.changes:
                write_atomic(
                    vault.root / change.path,
                    change.content,
                    expected_sha256=change.expected_sha256,
                    create=change.action == "create",
                )
                applied.append(change.path)
        if pending.exists():
            pending.unlink()
    report["applied"] = applied
    if commit:
        if not in_git(vault):
            raise KbError("not_git", "--commit needs the vault to be a Git repository")
        git(vault, "add", "--", *applied)
        message = plan.log_entry or plan.operation
        result = git(vault, "commit", "-m", f"kb {plan.operation}: {message}", "--", *applied, check=False)
        if result.returncode != 0:
            raise KbError("commit_failed", result.stderr.strip() or result.stdout.strip())
        report["commit"] = git(vault, "rev-parse", "HEAD").stdout.strip()
    return report
