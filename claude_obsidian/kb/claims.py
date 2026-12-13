"""Claim freshness (design section 4.7): `kb stale` and `kb recheck`.

A claim is a sentence that ends in a footnote whose label is a `sources[].id`
(OKF 5.1). Freshness has two parts that OKF keeps apart:

* `stale_after` (OKF 5.5) is the only freshness signal consumers read. kb
  never invents one. `kb recheck --mark-stale` sets it to now only when a
  check *found* a source change, because that is a known review date.
* The evidence that a source changed: the captured file's hash
  (`x-kb-sha256`), the extracted text's hash (`x-kb-text-sha256`), the
  server's `Last-Modified` (`sources[].last_modified`), and for arXiv the
  latest version number.

Network checks run only with `--fetch` and only for hosts in
`network.allowed_hosts`.
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import capture, yamlish
from .core import KbError, Plan, Vault, iter_bundle_files, sha256_file, utc_now
from .lint import as_list, parse_instant
from .notes import is_url, read_note


@dataclass
class SourceCheck:
    id: str
    resource: str
    result: str  # unchanged | changed | unknown | skipped
    detail: str
    claims: list[int] = field(default_factory=list)  # line numbers citing this id


def stale_notes(vault: Vault, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    found: list[dict[str, Any]] = []
    for path in iter_bundle_files(vault):
        note = read_note(path)
        if not note.is_concept:
            continue
        value = note.meta.get("stale_after")
        if value in (None, ""):
            continue
        when = parse_instant(value)
        if when is None or when <= now:
            found.append(
                {
                    "path": vault.rel(path),
                    "title": note.title,
                    "stale_after": str(value),
                    "reason": "malformed stale_after" if when is None else "past stale_after",
                }
            )
    found.sort(key=lambda item: item["stale_after"])
    return found


def claim_lines(text: str, label: str) -> list[int]:
    pattern = re.compile(r"\[\^" + re.escape(label) + r"\](?!:)")
    return [i for i, line in enumerate(text.splitlines(), 1) if pattern.search(line)]


ARXIV_VERSION = re.compile(r"\[v(\d+)\]")


def check_sources(vault: Vault, note_path: Path, *, fetch: bool = False) -> tuple[list[SourceCheck], dict[str, Any]]:
    note = read_note(note_path)
    meta = note.meta
    checks: list[SourceCheck] = []
    updates: dict[str, Any] = {}
    # The captured payload, if any: compare bytes with the hash taken at capture.
    payload_name = meta.get("x-kb-file")
    if payload_name and meta.get("x-kb-sha256"):
        payload = note_path.parent / str(payload_name)
        if payload.is_file():
            same = sha256_file(payload) == meta["x-kb-sha256"]
            checks.append(
                SourceCheck(
                    "(captured file)",
                    str(payload_name),
                    "unchanged" if same else "changed",
                    "bytes match the capture" if same else "the local copy changed after capture",
                )
            )
    for entry in as_list(meta.get("sources")):
        if not isinstance(entry, dict) or not entry.get("resource"):
            continue
        sid = str(entry.get("id") or "")
        resource = str(entry["resource"])
        check = SourceCheck(sid or "(no id)", resource, "skipped", "", claim_lines(note.text, sid) if sid else [])
        if not is_url(resource):
            check.detail = "not a URL; nothing to fetch"
        elif not fetch:
            check.detail = "pass --fetch to check it (allowed hosts only)"
        elif not capture.host_allowed(vault, resource):
            check.detail = "host not in network.allowed_hosts"
        else:
            try:
                fresh = capture.fetch(vault, resource)
            except KbError as exc:
                check.result, check.detail = "unknown", exc.message
            else:
                check.result, check.detail = compare(meta, entry, fresh)
                if fresh.last_modified:
                    updates.setdefault("last_modified", {})[sid] = fresh.last_modified
        checks.append(check)
    return checks, updates


def is_arxiv_host(url: str | None) -> bool:
    """True when the URL's host is arxiv.org or one of its subdomains."""
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower().rstrip(".")
    return host == "arxiv.org" or host.endswith(".arxiv.org")


def compare(meta: dict[str, Any], entry: dict[str, Any], fresh: capture.Payload) -> tuple[str, str]:
    arxiv = meta.get("x-kb-arxiv")
    if arxiv and fresh.kind == "html" and is_arxiv_host(fresh.resource):
        versions = [int(v) for v in ARXIV_VERSION.findall(fresh.data.decode("utf-8", "replace"))]
        known = meta.get("x-kb-arxiv-version")
        if versions and known:
            latest = max(versions)
            if latest > int(known):
                return "changed", f"arXiv has v{latest}; the note was written from v{known}"
            return "unchanged", f"arXiv latest is v{latest}"
    recorded = entry.get("last_modified")
    if recorded and fresh.last_modified:
        if parse_instant(fresh.last_modified) and parse_instant(recorded) and parse_instant(fresh.last_modified) > parse_instant(recorded):
            return "changed", f"Last-Modified moved from {recorded} to {fresh.last_modified}"
    known_text = meta.get("x-kb-text-sha256")
    if known_text and fresh.kind == "html":
        _, text = capture.html_text(fresh.data)
        if capture.text_sha256(text) != known_text:
            return "changed", "the page text differs from the captured text"
        return "unchanged", "the page text matches the capture"
    if recorded and fresh.last_modified:
        return "unchanged", f"Last-Modified is still {recorded}"
    return "unknown", "the server gave nothing to compare (no Last-Modified, no captured text)"


def plan_record(
    vault: Vault, note_path: Path, checks: list[SourceCheck], updates: dict[str, Any], *, mark_stale: bool
) -> Plan:
    """Write what the check found: `x-kb-checked`, newer `last_modified`, and
    `stale_after` = now only when a change was found and --mark-stale is set."""
    note = read_note(note_path)
    text = note.text
    plan = Plan("recheck")
    now = utc_now()
    text = yamlish.set_key(text, "x-kb-checked", now)
    if mark_stale and any(c.result == "changed" for c in checks):
        current = parse_instant(note.meta.get("stale_after"))
        if current is None or current > datetime.now(timezone.utc):
            text = yamlish.set_key(text, "stale_after", now)
            plan.messages.append("stale_after set to now because a source changed")
    plan.add(vault, note_path, text)
    changed = [c.id for c in checks if c.result == "changed"]
    plan.log_entry = f"**Recheck**: [{note.title}]({vault.rel(note_path)})" + (
        f": changed sources {', '.join(changed)}" if changed else ": no source change found"
    )
    return plan


def report(checks: list[SourceCheck]) -> list[dict[str, Any]]:
    return [asdict(c) for c in checks]
