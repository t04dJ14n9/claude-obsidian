"""Spaced review from daily notes (design section 4.8, decision D11).

Review items are concept notes with `x-kb-learned: YYYY-MM-DD` and a
`## Recall` section (questions the owner answers from memory).

Nothing is stored for scheduling. The history is the daily notes: under a
`## Review` heading (older vaults: `## Recall review`), each reviewed item is

    ### [Title](../resources/notes/some-note.md)
    **Rating:** good

with `again`, `hard`, `good` or `easy` (`**Result:** pass` counts as good,
`miss` as again). kb replays that history through FSRS-6, with the learned
date counting as a first `good`, so the schedule is reproducible from the
files and survives edits by hand.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from . import templates
from .core import Plan, Vault, iter_bundle_files, today
from .fsrs import RATINGS, Card, Scheduler
from .notes import read_note, relative_link

REVIEW_HEADINGS = ("review", "recall review")
_ITEM = re.compile(r"^###[ \t]+\[(?P<title>[^\]]*)\]\((?P<target>[^)\s]+)\)[ \t]*$")
_RATING = re.compile(r"^\*\*(?P<key>Rating|Result):\*\*[ \t]*(?P<value>[A-Za-z]*)", re.IGNORECASE)
_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})")


@dataclass
class Item:
    path: Path
    title: str
    learned: date
    history: list[tuple[date, int]] = field(default_factory=list)
    card: Card | None = None
    last: date | None = None
    due: date | None = None
    retrievability: float = 1.0


def parse_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def review_items(vault: Vault) -> dict[Path, Item]:
    items: dict[Path, Item] = {}
    for path in iter_bundle_files(vault):
        note = read_note(path)
        if not note.is_concept:
            continue
        learned = parse_date(note.meta.get("x-kb-learned"))
        if learned is None or not note.has_heading("Recall", 2):
            continue
        items[path.resolve()] = Item(path, note.title, learned)
    return items


def daily_notes(vault: Vault) -> list[tuple[date, Path]]:
    folder = vault.folder("daily")
    found: list[tuple[date, Path]] = []
    if not folder.is_dir():
        return found
    for path in folder.rglob("*.md"):
        match = _DAY.search(path.stem)
        if match:
            day = parse_date(match.group(1))
            if day:
                found.append((day, path))
    found.sort()
    return found


def grade_of(key: str, value: str) -> int | None:
    value = value.lower()
    if key.lower() == "rating":
        return RATINGS.get(value)
    return {"pass": 3, "miss": 1}.get(value)


def parse_review_section(text: str) -> list[tuple[str, int]]:
    """(link target, grade) for each rated item under a Review heading."""
    entries: list[tuple[str, int]] = []
    in_review = False
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            in_review = line[3:].strip().lower() in REVIEW_HEADINGS
            current = None
            continue
        if not in_review:
            continue
        match = _ITEM.match(line)
        if match:
            current = match.group("target")
            continue
        rating = _RATING.match(line.strip())
        if rating and current:
            grade = grade_of(rating.group("key"), rating.group("value"))
            if grade:
                entries.append((current, grade))
            current = None
    return entries


def replay(vault: Vault, items: dict[Path, Item], scheduler: Scheduler) -> None:
    events: dict[Path, list[tuple[date, int]]] = {p: [] for p in items}
    for day, path in daily_notes(vault):
        for target, grade in parse_review_section(path.read_text(encoding="utf-8", errors="replace")):
            resolved = (path.parent / unquote(target.partition("#")[0])).resolve()
            if resolved in events:
                events[resolved].append((day, grade))
    for key, item in items.items():
        history = sorted([(item.learned, 3)] + [e for e in events[key] if e[0] >= item.learned])
        card: Card | None = None
        last: date | None = None
        for day, grade in history:
            card = scheduler.review(card, grade, (day - last).days if last else 0)
            last = day
        item.history, item.card, item.last = history, card, last
        assert card is not None and last is not None
        item.due = last + timedelta(days=scheduler.interval(card.stability))


def due_items(vault: Vault, on: date | None = None, limit: int | None = None) -> list[Item]:
    config = vault.config.get("review", {})
    scheduler = Scheduler(config.get("weights"), float(config.get("desired_retention", 0.9)))
    on = on or today(vault.config)
    items = review_items(vault)
    replay(vault, items, scheduler)
    due = []
    for item in items.values():
        assert item.card and item.last and item.due
        item.retrievability = scheduler.retrievability((on - item.last).days, item.card.stability)
        if item.due <= on and item.last < on:
            due.append(item)
    due.sort(key=lambda i: (i.retrievability, i.due, i.title))
    cap = int(config.get("daily_limit", 5)) if limit is None else limit
    return due[:cap] if cap > 0 else due


def describe(vault: Vault, item: Item) -> dict[str, Any]:
    return {
        "path": vault.rel(item.path),
        "title": item.title,
        "due": item.due.isoformat() if item.due else None,
        "last_review": item.last.isoformat() if item.last else None,
        "reviews": len(item.history),
        "stability_days": round(item.card.stability, 2) if item.card else None,
        "recall_now": round(item.retrievability, 3),
    }


def plan_write(vault: Vault, items: list[Item], on: date | None = None) -> Plan:
    """Add today's due items to the daily note's Review section, unrated."""
    on = on or today(vault.config)
    path = vault.folder("daily") / f"{on.isoformat()}.md"
    if path.is_file():
        text = path.read_text(encoding="utf-8")
    else:
        text = templates.render(vault, "Daily", on.isoformat(), on.isoformat(), {"description": f"Daily note for {on.isoformat()}"})
    listed = {target for target, _ in _listed(text)}
    blocks = []
    for item in items:
        link = relative_link(path, item.path)
        if link in listed:
            continue
        blocks.append(f"### [{item.title}]({link})\n\nAnswer the Recall questions in the note from memory, then rate it.\n\n**Rating:** \n")
    plan = Plan("review")
    if not blocks:
        plan.messages.append("nothing new to add to today's review")
        return plan
    addition = "\n".join(blocks)
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    inserted = False
    i = 0
    while i < len(lines):
        out.append(lines[i])
        if not inserted and lines[i].startswith("## ") and lines[i][3:].strip().lower() in REVIEW_HEADINGS:
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                out.append(lines[j])
                j += 1
            if out and not out[-1].endswith("\n"):
                out[-1] += "\n"
            if out and out[-1].strip():
                out.append("\n")
            out.append(addition + "\n")
            inserted = True
            i = j
            continue
        i += 1
    if not inserted:
        if out and not out[-1].endswith("\n"):
            out.append("\n")
        out.append("\n## Review\n\n" + addition)
    plan.add(vault, path, "".join(out))
    plan.messages.append(f"{len(blocks)} item(s) added to {vault.rel(path)}")
    return plan


def _listed(text: str) -> list[tuple[str, str]]:
    found = []
    in_review = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_review = line[3:].strip().lower() in REVIEW_HEADINGS
        elif in_review:
            match = _ITEM.match(line)
            if match:
                found.append((match.group("target"), match.group("title")))
    return found


def report(vault: Vault, items: list[Item]) -> list[dict[str, Any]]:
    return [describe(vault, i) for i in items]


__all__ = ["due_items", "plan_write", "report", "asdict"]
