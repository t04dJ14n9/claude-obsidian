"""`kb init`, `kb new`, `kb verify` and `kb doctor`."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import indexer, templates, yamlish
from .core import (
    CONFIG_NAME,
    DEFAULT_CONFIG,
    KB_VERSION,
    STATE_DIR,
    KbError,
    Plan,
    Vault,
    check_portable_name,
    in_git,
    load_config,
    slugify,
    today,
    utc_now,
)
from .lint import as_list, parse_instant
from .notes import read_note

GITATTRIBUTES = """\
# Written by kb init. Markdown is text with LF endings on every platform;
# captured sources are binary and are stored with Git LFS.
*.md text eol=lf
*.json text eol=lf
resources/sources/** -text
*.pdf filter=lfs diff=lfs merge=lfs -text
*.epub filter=lfs diff=lfs merge=lfs -text
*.png filter=lfs diff=lfs merge=lfs -text
*.jpg filter=lfs diff=lfs merge=lfs -text
"""
GITIGNORE = "# kb's lock and crash marker\n.kb/\n"


def plan_init(root: Path, *, title: str, description: str, human: str, timezone: str) -> tuple[Plan, Vault]:
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if (root / CONFIG_NAME).exists():
        raise KbError("exists", f"{root / CONFIG_NAME} already exists; this folder is already a kb vault")
    config: dict[str, Any] = {
        "schema": DEFAULT_CONFIG["schema"],
        "title": title,
        "description": description,
        "license": DEFAULT_CONFIG["license"],
        "human": human,
        "timezone": timezone,
    }
    vault = Vault(root, load_config(root) | config)
    plan = Plan("setup")
    plan.add_create(vault, root / CONFIG_NAME, json.dumps(config, indent=2) + "\n")
    root_meta = {"okf_version": "0.3", "title": title, "description": description, "license": DEFAULT_CONFIG["license"]}
    root_index = (
        "---\n" + yamlish.dump_mapping(root_meta) + "---\n"
        f"# {title}\n\n"
        "Start from a map of content. Projects and areas hold work; resources hold what you learn.\n\n"
        f"{indexer.ROOT_START}\n{indexer.ROOT_END}\n"
    )
    for name, content in ((".gitattributes", GITATTRIBUTES), (".gitignore", GITIGNORE)):
        if not (root / name).exists():
            plan.add_create(vault, root / name, content)
    plan.add_create(vault, vault.bundle / "index.md", root_index)
    for key in ("projects", "areas", "resources", "archives", "mocs", "notes", "sources", "daily", "inbox", "agent"):
        folder = vault.folder(key)
        if key in {"daily", "inbox"}:
            keep = folder / ".gitkeep"
            if not folder.exists():
                plan.add_create(vault, keep, "")
    moc = vault.folder("mocs") / "reading.md"
    plan.add_create(vault, moc, templates.render(vault, "MOC", "Reading", "reading", {"description": "Papers and books by theme."}))
    plan.log_entry = f"**Initialization**: created the {title} knowledge base (OKF 0.3, PARA folders, Reading MOC)"
    plan.reindex = [vault.folder(k) for k in ("projects", "areas", "resources", "archives", "mocs", "notes", "sources", "agent")]
    plan.messages.append("empty folders get a generated index.md so they exist in Git")
    return plan, vault


def plan_new(vault: Vault, note_type: str, title: str, *, folder: str | None = None, area: str | None = None) -> tuple[Plan, Path]:
    if note_type not in templates.TYPES:
        raise KbError("unknown_type", f"unknown type {note_type!r}; one of: {', '.join(sorted(templates.TYPES))}")
    slug = slugify(title)
    problem = check_portable_name(slug)
    if problem:
        raise KbError("bad_name", f"{slug}: {problem}")
    extra: dict[str, Any] = {}
    plan = Plan("generic")
    if note_type == "Project":
        # A project is a folder: overview note, notes, assets, and its own log.
        base = vault.folder("projects") / slug
        path = base / "overview.md"
        if area:
            extra["x-kb-area"] = area
        plan.add_create(vault, path, templates.render(vault, note_type, title, slug, extra))
        for sub in ("notes", "assets"):
            plan.add_create(vault, base / sub / ".gitkeep", "")
        plan.add_create(vault, base / "log.md", f"# {title} log\n\n## {today(vault.config).isoformat()}\n* **Creation**: started the project.\n")
    elif note_type == "Daily":
        path = vault.folder("daily") / f"{today(vault.config).isoformat()}.md"
        plan.add_create(vault, path, templates.render(vault, note_type, today(vault.config).isoformat(), slug, extra))
    else:
        target = Path(folder) if folder else templates.folder_for(vault, note_type)
        if target is None:
            raise KbError("needs_folder", f"a {note_type} note needs --folder")
        if not target.is_absolute():
            target = vault.bundle / target
        path = target / f"{slug}.md"
        plan.add_create(vault, path, templates.render(vault, note_type, title, slug, extra))
    plan.log_entry = f"**Creation**: added the {note_type} [{title}]({vault.rel(path)})"
    if note_type != "Daily":
        plan.reindex = indexer.folders_touched(vault, [path])
    return plan, path


AGENT_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX", "CURSOR_AGENT", "AIDER_MODEL")


def plan_verify(vault: Vault, note_path: Path, typed_title: str | None = None) -> Plan:
    """Append a human verification event (OKF 5.2/5.3).

    Agents never write `verified`. This refuses when stdin is not a terminal or
    an agent session marker is set, and asks the person to type the note's
    title. These checks are weak; the real guarantee is that the owner runs it."""
    if any(os.environ.get(marker) for marker in AGENT_MARKERS):
        raise KbError("agent_session", "kb verify is for the owner, not an agent session")
    if not sys.stdin.isatty():
        raise KbError("no_terminal", "kb verify needs an interactive terminal")
    human = str(vault.config.get("human") or "").strip()
    if not human:
        raise KbError("no_human", 'set "human" in kb.json to your id first')
    note = read_note(note_path)
    if not note.is_concept:
        raise KbError("not_concept", f"{note_path} is not a concept")
    if typed_title is None:
        typed_title = input(f"Type the title to confirm you checked it ({note.title}): ")
    if typed_title.strip() != note.title:
        raise KbError("not_confirmed", "the title did not match; nothing written")
    events = as_list(note.meta.get("verified"))
    now = utc_now()
    generated_at = parse_instant((note.meta.get("generated") or {}).get("at")) if isinstance(note.meta.get("generated"), dict) else None
    if generated_at and parse_instant(now) and parse_instant(now) < generated_at:
        raise KbError("clock", "the clock is earlier than generated.at; fix the clock first")
    events = [e for e in events if isinstance(e, dict)] + [{"by": f"human:{human}", "at": now}]
    plan = Plan("generic")
    plan.add(vault, note_path, yamlish.set_key(note.text, "verified", events))
    plan.log_entry = f"**Verification**: {human} checked [{note.title}]({vault.rel(note_path)})"
    return plan


def doctor(vault: Vault) -> dict[str, Any]:
    state = vault.root / STATE_DIR
    report: dict[str, Any] = {
        "kb_version": KB_VERSION,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "vault": str(vault.root),
        "bundle": str(vault.bundle),
        "git": in_git(vault),
        "problems": [],
    }
    if (state / "lock").exists():
        report["problems"].append(f"{state / 'lock'} exists: another kb is writing, or one crashed (delete it if none runs)")
    if (state / "pending.json").exists():
        report["problems"].append(f"{state / 'pending.json'} exists: an earlier write did not finish; check `git status`")
    root_index = vault.bundle / "index.md"
    if not root_index.is_file():
        report["problems"].append("the bundle has no root index.md")
    else:
        meta = read_note(root_index).meta
        if meta.get("okf_version") != "0.3":
            report["problems"].append(f"root index okf_version is {meta.get('okf_version')!r}, not \"0.3\"")
    zone = vault.config.get("timezone")
    if zone:
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(zone)
        except Exception:
            report["problems"].append(
                f"time zone {zone!r} is unknown here (on Windows, `pip install tzdata`); kb uses the computer's local day"
            )
    if not vault.config.get("human"):
        report["problems"].append('kb.json has no "human" id; `kb verify` needs it')
    return report
