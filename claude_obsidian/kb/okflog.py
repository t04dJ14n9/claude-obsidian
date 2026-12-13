"""OKF section 9 log files: `## YYYY-MM-DD` headings, newest first, prose bullets."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .core import today

if TYPE_CHECKING:
    from .core import Plan, Vault

_DATE_HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2})[ \t]*$", re.MULTILINE)
DEFAULT_TITLE = "# Log\n"


def insert_entry(text: str, day: str, entry: str) -> str:
    """Put `* entry` under `## day`, adding the heading in date order (newest first)."""
    bullet = entry if entry.startswith("* ") else f"* {entry}"
    if not text.strip():
        text = DEFAULT_TITLE
    headings = list(_DATE_HEADING.finditer(text))
    for match in headings:
        if match.group(1) == day:
            end = match.end()
            # Newest entry first within the day: right after the heading line.
            return text[:end] + "\n" + bullet + text[end:]
    block = f"## {day}\n{bullet}\n\n"
    for match in headings:
        if match.group(1) < day:
            return text[:match.start()] + block + text[match.start():]
    if not text.endswith("\n"):
        text += "\n"
    if not text.endswith("\n\n"):
        text += "\n"
    return text + block.rstrip("\n") + "\n"


def add_entry_to_plan(vault: "Vault", plan: "Plan", entry: str) -> None:
    path = vault.bundle / "log.md"
    rel = vault.vault_rel(path)
    current = None
    for change in plan.changes:
        if change.path == rel:
            current = change.content.decode("utf-8")
    if current is None:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
    plan.add(vault, path, insert_entry(current, today(vault.config).isoformat(), entry))


def check_log(text: str) -> list[tuple[str, str]]:
    """Problems as (rule id, message)."""
    problems: list[tuple[str, str]] = []
    if text.startswith("---"):
        problems.append(("okf/log-frontmatter", "log.md has no frontmatter (OKF section 9)"))
    dates: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            match = re.fullmatch(r"## (\d{4}-\d{2}-\d{2})\s*", line)
            if not match:
                problems.append(("okf/log-heading", f"log heading is not YYYY-MM-DD: {line!r}"))
            else:
                dates.append(match.group(1))
    if dates != sorted(dates, reverse=True):
        problems.append(("okf/log-order", "log dates must be newest first"))
    if len(dates) != len(set(dates)):
        problems.append(("okf/log-duplicate-date", "a date heading appears twice"))
    return problems
