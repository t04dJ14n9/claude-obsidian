"""The `kb` command line. Run `python scripts/kb.py --help` (or `python -m claude_obsidian.kb`)."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable

from . import agent, annotations, aris, capture, claims, indexer, lint, review, vaultops
from .core import KB_VERSION, KbError, Plan, Vault, apply, find_vault


def _common(parser: argparse.ArgumentParser, *, writes: bool) -> None:
    parser.add_argument("--vault", help="vault folder (default: KB_VAULT, then the nearest kb.json)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    if writes:
        parser.add_argument("--dry-run", action="store_true", help="print the plan and its plan_sha256; write nothing")
        parser.add_argument("--expect-plan", metavar="SHA256", help="apply only if the plan still has this plan_sha256")
        parser.add_argument("--allow-dirty", action="store_true", help="allow a multi-file write over uncommitted changes")
        parser.add_argument("--commit", action="store_true", help="git commit exactly the written files (never pushes)")


def emit(args: argparse.Namespace, data: Any, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, ensure_ascii=False, default=str))
    elif text:
        print(text)


def plan_text(report: dict[str, Any]) -> str:
    lines = []
    verb = "Would write" if "applied" not in report else "Wrote"
    if report["changes"]:
        lines.append(f"{verb} ({report['operation']}):")
        for change in report["changes"]:
            lines.append(f"  {change['action']:7} {change['path']}")
    else:
        lines.append("Nothing to write.")
    if report.get("reindex"):
        lines.append("Then refresh index.md in: " + ", ".join(report["reindex"]))
    for message in report.get("messages") or []:
        lines.append(f"Note: {message}")
    if "applied" not in report:
        lines.append(f"plan_sha256 {report['plan_sha256']}")
    if report.get("commit"):
        lines.append(f"Committed {report['commit'][:12]}")
    return "\n".join(lines)


def run_plan(args: argparse.Namespace, vault: Vault, plan: Plan, extra: dict[str, Any] | None = None) -> int:
    if args.dry_run:
        plan.finalize(vault)
        report = plan.report(vault)
    else:
        report = apply(vault, plan, expect_plan=args.expect_plan, allow_dirty=args.allow_dirty, commit=args.commit)
    if extra:
        report.update(extra)
    emit(args, report, plan_text(report))
    return 0


# --------------------------------------------------------------------------- commands

def cmd_init(args: argparse.Namespace) -> int:
    plan, vault = vaultops.plan_init(
        Path(args.path), title=args.title, description=args.description, human=args.human or "", timezone=args.timezone or ""
    )
    return run_plan(args, vault, plan)


def cmd_new(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    plan, path = vaultops.plan_new(vault, args.type, args.title, folder=args.folder, area=args.area)
    return run_plan(args, vault, plan, {"note": vault.rel(path)})


def cmd_capture(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    if capture.is_url(args.source):
        if not args.fetch:
            raise KbError(
                "needs_fetch",
                "capturing a URL downloads it; pass --fetch (the host must be in network.allowed_hosts), "
                "or save the page yourself and run `kb capture FILE --resource URL`",
            )
        payload = capture.fetch(vault, args.source)
    else:
        path = Path(args.source).expanduser()
        if path.is_symlink():
            raise KbError("symlink", f"{path} is a symbolic link; capture the file itself")
        payload = capture.read_payload(path)
    plan, note = capture.plan_capture(
        vault, payload, note_type=args.type, title=args.title, source_id=args.id, resource=args.resource
    )
    return run_plan(args, vault, plan, {"note": vault.rel(note)})


def _notes_arg(vault: Vault, values: list[str], all_flag: bool) -> list[Path]:
    if all_flag:
        folder = vault.folder("sources")
        return sorted(p for p in folder.glob("*/*.md") if p.stem == p.parent.name and (p.parent / "source.pdf").exists())
    if not values:
        raise KbError("usage", "name a source note, or pass --all")
    return [Path(v).expanduser().resolve() for v in values]


def cmd_pdf_sync(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    combined = Plan("pdf-sync")
    entries = []
    for note in _notes_arg(vault, args.notes, args.all):
        plan = annotations.plan_sync(vault, note)
        for change in plan.changes:
            combined.changes.append(change)
        combined.messages += plan.messages
        if plan.log_entry:
            entries.append(plan.log_entry.split(": ", 1)[1])
    if entries:
        combined.log_entry = "**Highlights**: " + "; ".join(entries)
    return run_plan(args, vault, combined)


def cmd_index(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    plan = Plan("index")
    skipped = indexer.plan_indexes(vault, plan)
    if args.check:
        stale = [c.path for c in plan.changes]
        emit(args, {"stale": stale, "hand_written": skipped}, "\n".join(f"stale {p}" for p in stale) or "Indexes are current.")
        return 1 if stale else 0
    plan.messages += [f"left the hand-written {p} alone" for p in skipped]
    return run_plan(args, vault, plan)


def cmd_log(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    plan = Plan("generic")
    plan.log_entry = args.entry
    return run_plan(args, vault, plan)


def cmd_lint(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    problems = lint.lint(vault, require_content=args.require_content)
    if args.json:
        print(lint.to_json(problems))
    else:
        for problem in problems:
            if problem.severity != "info" or args.verbose:
                print(problem.text())
        counts = lint.summary(problems)["counts"]
        print(f"{counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} note(s)" + ("" if args.verbose else " (-v shows notes)"))
    return lint.exit_code(problems, args.strict)


def cmd_stale(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    found = claims.stale_notes(vault)
    emit(args, found, "\n".join(f"{i['stale_after']}  {i['path']}  ({i['reason']})" for i in found) or "Nothing is past stale_after.")
    return 0


def cmd_recheck(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    note = Path(args.note).expanduser().resolve()
    checks, updates = claims.check_sources(vault, note, fetch=args.fetch)
    data = claims.report(checks)
    if not args.record:
        lines = [f"{c.result:9} {c.id}: {c.detail}" + (f" (claims on lines {', '.join(map(str, c.claims))})" if c.claims else "") for c in checks]
        emit(args, data, "\n".join(lines) or "The note has no sources.")
        return 0
    plan = claims.plan_record(vault, note, checks, updates, mark_stale=args.mark_stale)
    return run_plan(args, vault, plan, {"checks": data})


def cmd_review(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    on = date.fromisoformat(args.date) if args.date else None
    items = review.due_items(vault, on, limit=0 if args.all else None)
    if not args.write:
        data = review.report(vault, items)
        emit(
            args,
            data,
            "\n".join(f"{d['title']}  ({d['path']}, due {d['due']}, recall now {d['recall_now']:.0%})" for d in data)
            or "Nothing is due.",
        )
        return 0
    return run_plan(args, vault, review.plan_write(vault, items, on))


def cmd_verify(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    return run_plan(args, vault, vaultops.plan_verify(vault, Path(args.note).expanduser().resolve()))


def cmd_agent(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    if args.agent_command == "inventory":
        return run_plan(args, vault, agent.plan_inventory(vault))
    return run_plan(args, vault, agent.plan_import(vault, Path(args.dir), args.name))


def cmd_aris(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    workspace = Path(args.workspace).expanduser().resolve()
    result = aris.dedup(vault, workspace)
    if not args.capture:
        lines = [f"known {k['file']} -> {k['in_vault']} ({k['match']})" for k in result["known"]]
        lines += [f"new   {n['file']}" for n in result["new"]]
        emit(args, result, "\n".join(lines) or "No PDFs in the workspace.")
        return 0
    reports = []
    for item in result["new"]:
        payload = capture.read_payload(workspace / item["file"])
        plan, note = capture.plan_capture(vault, payload, note_type="Paper")
        if args.dry_run:
            plan.finalize(vault)
            reports.append(plan.report(vault))
        else:
            reports.append(apply(vault, plan, allow_dirty=args.allow_dirty, commit=args.commit))
    emit(args, reports, "\n\n".join(plan_text(r) for r in reports) or "Nothing new to capture.")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    vault = find_vault(args.vault)
    report = vaultops.doctor(vault)
    text = "\n".join(f"{k}: {v}" for k, v in report.items() if k != "problems")
    text += "\n" + ("\n".join(f"problem: {p}" for p in report["problems"]) or "No problems found.")
    emit(args, report, text)
    return 1 if report["problems"] else 0


# --------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kb", description="A light, OKF 0.3 knowledge base: PARA + MOCs, sources, review.")
    parser.add_argument("--version", action="version", version=f"kb {KB_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, func: Callable[[argparse.Namespace], int], help_text: str, *, writes: bool) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text)
        _common(p, writes=writes)
        p.set_defaults(func=func)
        return p

    p = add("init", cmd_init, "Create a vault: kb.json, OKF root index, log, PARA folders, Reading MOC", writes=True)
    p.add_argument("path")
    p.add_argument("--title", default="Knowledge base")
    p.add_argument("--description", default="Personal notes on papers, books, projects and areas.")
    p.add_argument("--human", help="your id for `verified` events, written as human:<id>")
    p.add_argument("--timezone", help="IANA zone for calendar days, e.g. Europe/Berlin")

    p = add("new", cmd_new, "Create a note from a type template", writes=True)
    p.add_argument("type", help="Project, Area, MOC, Note, Paper, Book, Article, Repository, Report, Daily, ...")
    p.add_argument("title")
    p.add_argument("--folder", help="bundle-relative folder (types without a home folder need it)")
    p.add_argument("--area", help="for a Project: the area it belongs to")

    p = add("capture", cmd_capture, "Capture a PDF, page or file into its own source folder", writes=True)
    p.add_argument("source", help="a file, or an https URL with --fetch")
    p.add_argument("--type", help="note type (default Paper for PDFs, Article otherwise)")
    p.add_argument("--title")
    p.add_argument("--id", help="source id, e.g. an arXiv id")
    p.add_argument("--resource", help="canonical URL of a file you saved yourself")
    p.add_argument("--fetch", action="store_true", help="download the URL (allowed hosts only)")

    pdf = sub.add_parser("pdf", help="PDF helpers").add_subparsers(dest="pdf_command", required=True)
    p = pdf.add_parser("sync", help="Copy Lumiere highlights into source notes")
    _common(p, writes=True)
    p.add_argument("notes", nargs="*")
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_pdf_sync)

    p = add("index", cmd_index, "Regenerate index.md files (or --check them)", writes=True)
    p.add_argument("--check", action="store_true")

    p = add("log", cmd_log, "Add an entry to log.md", writes=True)
    p.add_argument("entry", help='e.g. "**Update**: read chapter 3 of [the book](resources/sources/x/x.md)"')

    p = add("lint", cmd_lint, "Check OKF 0.3 conformance and kb conventions (read-only)", writes=False)
    p.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    p.add_argument("--require-content", action="store_true", help="treat Git LFS pointers as errors")
    p.add_argument("-v", "--verbose", action="store_true", help="also show notes (info)")

    add("stale", cmd_stale, "List notes past stale_after (read-only)", writes=False)

    p = add("recheck", cmd_recheck, "Check a note's sources for changes", writes=True)
    p.add_argument("note")
    p.add_argument("--fetch", action="store_true", help="fetch URL sources (allowed hosts only)")
    p.add_argument("--record", action="store_true", help="write x-kb-checked to the note")
    p.add_argument("--mark-stale", action="store_true", help="with --record: set stale_after to now if a source changed")

    p = add("review", cmd_review, "List notes due for recall review (FSRS-6)", writes=True)
    p.add_argument("--write", action="store_true", help="add them to today's daily note")
    p.add_argument("--date", help="as if today were YYYY-MM-DD")
    p.add_argument("--all", action="store_true", help="no daily limit")

    p = add("verify", cmd_verify, "Record that you (a human) checked a note; for the owner, not agents", writes=True)
    p.add_argument("note")

    agent_sub = sub.add_parser("agent", help="Keep the agent setup in the knowledge base").add_subparsers(
        dest="agent_command", required=True
    )
    inv = agent_sub.add_parser("inventory", help="write agent/inventory.md (names only)")
    _common(inv, writes=True)
    inv.set_defaults(func=cmd_agent)
    imp = agent_sub.add_parser("import", help="copy a skill folder into agent/skills/")
    _common(imp, writes=True)
    imp.set_defaults(func=cmd_agent)
    imp.add_argument("dir")
    imp.add_argument("--name")

    p = add("aris", cmd_aris, "Compare an ARIS research workspace with the vault", writes=True)
    p.add_argument("aris_command", choices=["dedup"])
    p.add_argument("workspace")
    p.add_argument("--capture", action="store_true", help="capture the new PDFs as Paper sources")

    add("doctor", cmd_doctor, "Check the vault setup (read-only)", writes=False)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KbError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"error": exc.code, "message": exc.message}, indent=2))
        else:
            print(f"kb: {exc.code}: {exc.message}", file=sys.stderr)
        return 2 if exc.code == "usage" else 1
