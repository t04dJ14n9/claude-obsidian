#!/usr/bin/env python3
"""Hermetic tests for the kb layer (claude_obsidian/kb). Synthetic vaults only.

Runs on Linux, macOS and native Windows (the windows-smoke CI job runs it).
No network: URL fetches are refused before any connection is made.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from claude_obsidian.kb import annotations, aris, capture, claims, cli, core, fsrs, indexer, lint, okflog, review, vaultops, yamlish  # noqa: E402
from claude_obsidian.kb import agent as agent_mod  # noqa: E402
from claude_obsidian.kb.core import KbError, Plan, Vault, apply, find_vault  # noqa: E402
from claude_obsidian.kb.notes import encode_link_path, read_note, relative_link  # noqa: E402

PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
HAS_GIT = shutil.which("git") is not None


def sidecar_v2(note_page_obj: int = 7) -> dict:
    return {
        "version": 2,
        "bundle": {
            "format": "embedpdf",
            "version": 1,
            "pages": [
                {"page": {"kind": "ref", "objectNumber": 3}, "position": 0, "size": {"width": 612, "height": 792}},
                {"page": {"kind": "ref", "objectNumber": note_page_obj}, "position": 1, "size": {"width": 612, "height": 792}},
            ],
            "items": [
                {"data": {"subtype": "highlight", "color": "#a5d6a7", "contents": "key  claim", "page": {"objectNumber": note_page_obj}, "rect": [50, 500, 300, 520]}},
                {"data": {"subtype": "highlight", "color": "#FFF59D", "contents": None, "page": {"objectNumber": 3}, "rect": [50, 600, 300, 620]}},
                {"data": {"subtype": "highlight", "color": "#fff59d", "contents": "higher on page 1", "page": {"objectNumber": 3}, "rect": [50, 700, 300, 720]}},
                {"data": {"subtype": "link", "page": {"objectNumber": 3}}},
            ],
            "resources": [],
        },
    }


class VaultCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="kb-test-")
        self.tmp = Path(self._tmp.name).resolve()
        self.root = self.tmp / "vault"
        plan, self.vault = vaultops.plan_init(self.root, title="Test KB", description="A test vault.", human="tester", timezone="")
        apply(self.vault, plan)
        self.vault = find_vault(str(self.root))
        self.env = mock.patch.dict(os.environ, {"KB_VAULT": ""}, clear=False)
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def pdf(self, name: str = "2401.12345v2_Attention_Sinks.pdf", data: bytes = PDF_BYTES) -> Path:
        path = self.tmp / "downloads" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def capture_pdf(self, **kwargs) -> Path:
        plan, note = capture.plan_capture(self.vault, capture.read_payload(self.pdf(**kwargs)))
        apply(self.vault, plan)
        return note

    def problems(self, **kwargs) -> dict[str, list[lint.Problem]]:
        found: dict[str, list[lint.Problem]] = {}
        for problem in lint.lint(self.vault, **kwargs):
            found.setdefault(problem.rule, []).append(problem)
        return found


# --------------------------------------------------------------------------- YAML subset

class YamlTests(unittest.TestCase):
    def test_loads_block_flow_and_scalars(self) -> None:
        text = (
            'type: Paper\ntitle: "A: quoted"\ncount: 3\nok: true\nnothing: null\n'
            "tags: [a, 'b c']\nsources:\n  - { id: x, resource: ./source.pdf }\n  - id: y\n    resource: https://e.org/\n"
            "generated: { by: kb/0.1.0, at: \"2026-12-13T00:00:00Z\" }\nbody: |\n  line one\n  line two\n"
        )
        data = yamlish.loads(text)
        self.assertEqual("A: quoted", data["title"])
        self.assertEqual(3, data["count"])
        self.assertIs(True, data["ok"])
        self.assertIsNone(data["nothing"])
        self.assertEqual(["a", "b c"], data["tags"])
        self.assertEqual("y", data["sources"][1]["id"])
        self.assertEqual("line one\nline two\n", data["body"])

    def test_unsupported_features_are_reported_not_misread(self) -> None:
        with self.assertRaises(yamlish.YamlUnsupported):
            yamlish.loads("a: &anchor 1\nb: *anchor\n")

    def test_set_key_keeps_other_bytes_and_crlf(self) -> None:
        text = "---\r\ntype: Note\r\n# keep me\r\nlist:\r\n  - a\r\n---\r\nBody\r\n"
        out = yamlish.set_key(text, "status", "draft")
        self.assertIn("# keep me\r\n", out)
        self.assertIn("status: draft\r\n", out)
        self.assertTrue(out.endswith("---\r\nBody\r\n"))
        replaced = yamlish.set_key(out, "list", ["b"])
        self.assertIn("list: [b]\r\n", replaced)
        self.assertNotIn("  - a", replaced)

    def test_split_frontmatter_handles_bom_and_none(self) -> None:
        front, body, _ = yamlish.split_frontmatter("\ufeff---\ntype: X\n---\nHi\n")
        self.assertEqual("type: X\n", front)
        self.assertEqual("Hi\n", body)
        self.assertIsNone(yamlish.split_frontmatter("# no frontmatter\n")[0])

    def test_date_like_titles_are_quoted(self) -> None:
        self.assertIn('title: "2026-12-20"', yamlish.dump_mapping({"title": "2026-12-20"}))


# --------------------------------------------------------------------------- portability

class PortabilityTests(unittest.TestCase):
    def test_slugify_is_portable(self) -> None:
        self.assertEqual("con-note", core.slugify("CON"))
        self.assertEqual("efficient-streaming-lms", core.slugify("Efficient Streaming LMs!"))
        self.assertEqual("cafe-resume", core.slugify("Café résumé"))
        self.assertLessEqual(len(core.slugify("x" * 300)), core.SLUG_MAX)
        self.assertIsNone(core.check_portable_name(core.slugify('a<b>:c"d|e?f*')))

    def test_check_portable_name(self) -> None:
        self.assertIsNotNone(core.check_portable_name("aux.md"))
        self.assertIsNotNone(core.check_portable_name("trailing."))
        self.assertIsNotNone(core.check_portable_name("a:b"))

    def test_links_are_relative_and_percent_encoded(self) -> None:
        base = Path("/v/resources/notes/a.md")
        self.assertEqual("../sources/my%20paper/my%20paper.md", relative_link(base, Path("/v/resources/sources/my paper/my paper.md")))
        self.assertEqual("100%25%20%28draft%29.md", encode_link_path("100% (draft).md"))


# --------------------------------------------------------------------------- init, index, log

class InitIndexLogTests(VaultCase):
    def test_init_makes_a_clean_okf_bundle(self) -> None:
        meta = read_note(self.root / "index.md").meta
        self.assertEqual("0.3", meta["okf_version"])
        self.assertEqual("Test KB", meta["title"])
        for folder in ("projects", "areas", "resources/notes", "resources/sources", "resources/mocs", "archives", "agent"):
            self.assertTrue((self.root / folder / "index.md").is_file(), folder)
        self.assertIn("*.md text eol=lf", (self.root / ".gitattributes").read_text(encoding="utf-8"))
        problems = lint.lint(self.vault)
        self.assertEqual([], [p for p in problems if p.severity != "info"], [p.text() for p in problems])
        with self.assertRaises(KbError):
            vaultops.plan_init(self.root, title="Again", description="", human="", timezone="")

    def test_subfolder_index_has_no_frontmatter_and_root_keeps_its_own(self) -> None:
        root_index = self.root / "index.md"
        text = root_index.read_text(encoding="utf-8").replace("Start from", "My own words. Start from")
        root_index.write_text(text, encoding="utf-8")
        self.write("resources/notes/kv-cache.md", "---\ntype: Note\ndescription: Why it grows.\n---\n# KV cache\n")
        plan = Plan("index")
        indexer.plan_indexes(self.vault, plan)
        apply(self.vault, plan)
        notes_index = (self.root / "resources/notes/index.md").read_text(encoding="utf-8")
        self.assertFalse(notes_index.startswith("---"))
        self.assertIn("* [KV cache](kv-cache.md) - Why it grows.", notes_index)
        new_root = root_index.read_text(encoding="utf-8")
        self.assertIn("My own words.", new_root)
        self.assertTrue(new_root.startswith('---\nokf_version: "0.3"'))

    def test_hand_written_subfolder_index_is_left_alone(self) -> None:
        self.write("areas/index.md", "# Areas\n\n* [Health](health.md) - mine\n")
        plan = Plan("index")
        skipped = indexer.plan_indexes(self.vault, plan)
        self.assertIn("areas/index.md", skipped)
        self.assertNotIn("areas/index.md", [c.path for c in plan.changes])

    def test_log_is_newest_first_and_grouped_by_day(self) -> None:
        text = okflog.insert_entry("# Log\n\n## 2026-12-10\n* **Old**: a\n", "2026-12-12", "**New**: b")
        text = okflog.insert_entry(text, "2026-12-12", "**Newer**: c")
        text = okflog.insert_entry(text, "2026-12-11", "**Middle**: d")
        days = [line for line in text.splitlines() if line.startswith("## ")]
        self.assertEqual(["## 2026-12-12", "## 2026-12-11", "## 2026-12-10"], days)
        self.assertLess(text.index("Newer"), text.index("**New**"))
        self.assertEqual([], okflog.check_log(text))
        self.assertIn("okf/log-order", [r for r, _ in okflog.check_log("## 2026-01-01\n## 2026-02-01\n")])
        self.assertIn("okf/log-frontmatter", [r for r, _ in okflog.check_log("---\na: 1\n---\n")])

    def test_new_project_is_a_folder_with_its_own_log(self) -> None:
        plan, path = vaultops.plan_new(self.vault, "Project", "Garden redesign", area="research")
        apply(self.vault, plan)
        self.assertEqual(self.root / "projects/garden-redesign/overview.md", path)
        self.assertTrue((path.parent / "notes").is_dir())
        self.assertEqual("research", read_note(path).meta["x-kb-area"])
        self.assertIn("garden-redesign/index.md", (self.root / "projects/index.md").read_text(encoding="utf-8"))
        self.assertEqual([], okflog.check_log((path.parent / "log.md").read_text(encoding="utf-8")))

    def test_vault_template_override(self) -> None:
        self.write("templates/Note.md.tmpl", "# {{title}}\n\nMy template for {{slug}}.\n")
        plan, path = vaultops.plan_new(self.vault, "Note", "Roofline model")
        apply(self.vault, plan)
        self.assertIn("My template for roofline-model.", path.read_text(encoding="utf-8"))
        self.assertNotIn("templates", [p.rule for p in lint.lint(self.vault)])


# --------------------------------------------------------------------------- write safety

class WriteSafetyTests(VaultCase):
    def test_dry_run_hash_matches_apply_and_expect_plan_guards(self) -> None:
        plan, _ = capture.plan_capture(self.vault, capture.read_payload(self.pdf()))
        plan.finalize(self.vault)
        reviewed = plan.report(self.vault)["plan_sha256"]
        again, _ = capture.plan_capture(self.vault, capture.read_payload(self.pdf()))
        with self.assertRaises(KbError) as caught:
            apply(self.vault, again, expect_plan="0" * 64)
        self.assertEqual("plan_mismatch", caught.exception.code)
        report = apply(self.vault, again, expect_plan=reviewed)
        self.assertEqual(reviewed, report["plan_sha256"])

    def test_creates_never_overwrite_and_replaces_check_the_hash(self) -> None:
        target = self.write("resources/notes/a.md", "---\ntype: Note\n---\nA\n")
        plan = Plan("generic")
        plan.add(self.vault, target, "---\ntype: Note\n---\nB\n")
        target.write_text("someone else\n", encoding="utf-8")
        with self.assertRaises(KbError) as caught:
            apply(self.vault, plan)
        self.assertEqual("changed_underneath", caught.exception.code)
        with self.assertRaises(KbError):
            Plan("x").add_create(self.vault, target, "y")

    def test_lock_and_crash_marker(self) -> None:
        state = self.root / core.STATE_DIR
        state.mkdir(exist_ok=True)
        (state / "lock").write_text("{}", encoding="utf-8")
        plan = Plan("generic")
        plan.add(self.vault, self.root / "inbox/a.md", "a\n")
        with self.assertRaises(KbError) as caught:
            apply(self.vault, plan)
        self.assertEqual("locked", caught.exception.code)
        (state / "lock").unlink()
        (state / "pending.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(KbError) as caught:
            apply(self.vault, plan)
        self.assertEqual("interrupted", caught.exception.code)
        self.assertTrue(any("pending" in p for p in vaultops.doctor(self.vault)["problems"]))

    def test_paths_cannot_leave_the_vault(self) -> None:
        with self.assertRaises(KbError):
            Plan("x").add(self.vault, self.root / ".." / "escape.md", "x")

    @unittest.skipUnless(HAS_GIT, "git is not installed")
    def test_dirty_targets_block_multi_file_writes_but_log_does_not(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.email=t@example.com", "-c", "user.name=T", "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.email=t@example.com", "-c", "user.name=T", "commit", "-qm", "init"], check=True)
        reading = self.root / "resources/mocs/reading.md"
        reading.write_text(reading.read_text(encoding="utf-8") + "\nmine\n", encoding="utf-8")
        plan = Plan("generic")
        plan.add(self.vault, reading, "replaced\n")
        plan.add(self.vault, self.root / "inbox/b.md", "b\n")
        with self.assertRaises(KbError) as caught:
            apply(self.vault, plan)
        self.assertEqual("dirty_targets", caught.exception.code)
        # An uncommitted log.md does not block, and its text is kept.
        (self.root / "log.md").write_text((self.root / "log.md").read_text(encoding="utf-8") + "\nnote by hand\n", encoding="utf-8")
        plan, _ = vaultops.plan_new(self.vault, "Note", "Fine")
        apply(self.vault, plan)
        self.assertIn("note by hand", (self.root / "log.md").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- capture

class CaptureTests(VaultCase):
    def test_pdf_capture_makes_one_visible_folder(self) -> None:
        note = self.capture_pdf()
        folder = self.root / "resources/sources/2401.12345-attention-sinks"
        self.assertEqual(folder / "2401.12345-attention-sinks.md", note)
        self.assertEqual(PDF_BYTES, (folder / "source.pdf").read_bytes())
        meta = read_note(note).meta
        self.assertEqual("Paper", meta["type"])
        self.assertEqual(core.sha256_bytes(PDF_BYTES), meta["x-kb-sha256"])
        self.assertEqual("2401.12345", meta["x-kb-arxiv"])
        self.assertEqual(2, meta["x-kb-arxiv-version"])
        self.assertEqual("2401.12345", meta["sources"][0]["id"])
        self.assertEqual("kb/" + core.KB_VERSION, meta["generated"]["by"])
        self.assertIn("2401.12345-attention-sinks/2401.12345-attention-sinks.md", (self.root / "resources/sources/index.md").read_text(encoding="utf-8"))
        self.assertIn("**Capture**", (self.root / "log.md").read_text(encoding="utf-8"))
        problems = lint.lint(self.vault)
        self.assertEqual([], [p.text() for p in problems if p.severity != "info"])

    def test_duplicates_are_refused_by_bytes_and_by_arxiv_id(self) -> None:
        self.capture_pdf()
        with self.assertRaises(KbError) as caught:
            capture.plan_capture(self.vault, capture.read_payload(self.pdf("copy.pdf")))
        self.assertEqual("duplicate", caught.exception.code)
        with self.assertRaises(KbError) as caught:
            capture.plan_capture(self.vault, capture.read_payload(self.pdf("2401.12345v3.pdf", PDF_BYTES + b"% v3\n")))
        self.assertIn("arXiv", caught.exception.message)

    def test_extractor_runs_as_an_argument_list(self) -> None:
        script = self.tmp / "extract.py"
        script.write_text("import sys\nopen(sys.argv[2], 'w').write('# extracted ' + sys.argv[1][-10:] + '\\n')\n", encoding="utf-8")
        self.vault.config["extractors"] = {"pdf": {"name": "test-extractor", "command": [sys.executable, str(script), "{input}", "{output}"]}}
        note = self.capture_pdf()
        self.assertIn("# extracted", (note.parent / "source.extract.md").read_text(encoding="utf-8"))
        self.assertEqual("test-extractor", read_note(note).meta["x-kb-extractor"])

    def test_html_capture_extracts_text_and_records_resource(self) -> None:
        page = self.tmp / "roofline.html"
        page.write_text(
            "<html><head><title>Roofline model</title><script>evil()</script></head>"
            "<body><nav>menu</nav><h1>Roofline</h1><p>Compute  bound vs&nbsp;memory bound.</p></body></html>",
            encoding="utf-8",
        )
        plan, note = capture.plan_capture(self.vault, capture.read_payload(page), resource="https://example.org/roofline")
        apply(self.vault, plan)
        extract = (note.parent / "source.extract.md").read_text(encoding="utf-8")
        self.assertIn("# Roofline", extract)
        self.assertIn("Compute bound vs memory bound.", extract)
        self.assertNotIn("evil", extract)
        self.assertNotIn("menu", extract)
        meta = read_note(note).meta
        self.assertEqual("Article", meta["type"])
        self.assertEqual("https://example.org/roofline", meta["resource"])
        self.assertEqual(capture.text_sha256(extract), meta["x-kb-text-sha256"])

    def test_network_is_refused_unless_the_host_is_allowed(self) -> None:
        with mock.patch("urllib.request.OpenerDirector.open") as opener:
            with self.assertRaises(KbError) as caught:
                capture.fetch(self.vault, "https://example.org/page")
            self.assertEqual("host_not_allowed", caught.exception.code)
            with self.assertRaises(KbError):
                capture.fetch(self.vault, "http://example.org/page")
            opener.assert_not_called()
        self.vault.config["network"] = {"allowed_hosts": ["arxiv.org"]}
        self.assertTrue(capture.host_allowed(self.vault, "https://export.arxiv.org/abs/1"))
        self.assertFalse(capture.host_allowed(self.vault, "https://arxiv.org.evil.example/abs/1"))

    def test_cli_capture_of_a_url_needs_fetch(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["capture", "https://example.org/x", "--vault", str(self.root), "--json"])
        self.assertEqual(1, code)
        self.assertEqual("needs_fetch", json.loads(out.getvalue())["error"])


# --------------------------------------------------------------------------- Lumiere highlights

class HighlightTests(VaultCase):
    def put_sidecar(self, data: dict) -> None:
        folder = self.root / ".lumiere/pdf-annotations"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{core.sha256_bytes(PDF_BYTES)}.json").write_text(json.dumps(data), encoding="utf-8")

    def test_sync_writes_page_colour_and_comment_in_reading_order(self) -> None:
        note = self.capture_pdf()
        generated = read_note(note).meta["generated"]
        self.put_sidecar(sidecar_v2())
        self.assertIn("kb/highlights-unsynced", self.problems())
        apply(self.vault, annotations.plan_sync(self.vault, note))
        text = note.read_text(encoding="utf-8")
        block = text[text.index(annotations.START): text.index(annotations.END)]
        lines = [line for line in block.splitlines() if line.startswith("* ")]
        self.assertEqual(
            [
                "* [p. 1](source.pdf#page=1) yellow: higher on page 1",
                "* [p. 1](source.pdf#page=1) yellow",
                "* [p. 2](source.pdf#page=2) green: key claim",
            ],
            lines,
        )
        self.assertTrue((note.parent / "source.annotations.json").is_file())
        self.assertEqual(generated, read_note(note).meta["generated"], "a sync is a trivial edit (OKF 5.2)")
        self.assertNotIn("kb/highlights-unsynced", self.problems())
        # Idempotent: a second sync writes nothing.
        self.assertEqual([], annotations.plan_sync(self.vault, note).changes)
        self.assertIn("[^2401.12345]: Attention Sinks", note.read_text(encoding="utf-8"))

    def test_legacy_v1_sidecar(self) -> None:
        found = annotations.parse_sidecar({"version": 1, "annotations": [{"annotation": {"pageIndex": 4, "color": "#90caf9", "contents": "x", "rect": [0, 0, 1, 1]}}]})
        self.assertEqual([(5, "blue", "x")], [(h.page, h.colour, h.comment) for h in found])

    def test_unknown_sidecar_is_refused(self) -> None:
        with self.assertRaises(KbError):
            annotations.parse_sidecar({"version": 9})

    def test_no_sidecar_writes_nothing(self) -> None:
        note = self.capture_pdf()
        plan = annotations.plan_sync(self.vault, note)
        self.assertEqual([], plan.changes)
        self.assertTrue(plan.messages)


# --------------------------------------------------------------------------- lint

class LintTests(VaultCase):
    def test_okf_and_link_rules(self) -> None:
        self.write("resources/notes/target.md", "---\ntype: Note\n---\n# Target\n\n## What's left\n")
        self.write(
            "resources/notes/links.md",
            "---\ntype: Note\n---\n# Links\n\n"
            "[ok](target.md) [frag ok](target.md#whats-left) [frag bad](target.md#nope)\n"
            "[[target]] [gone](missing.md) [out](../../../outside.md) [case](Target.md)\n"
            "[hidden](../../.kb/lock) [url](https://example.org/x)\n"
            "```\n[in code](missing-in-code.md)\n```\n",
        )
        self.write("resources/notes/sub/index.md", "---\ntitle: no\n---\n# Bad\n")
        self.write("resources/notes/plain.md", "# no type\n")
        self.write("resources/notes/bad-yaml.md", "---\ntype: [unclosed\n---\n")
        self.write("resources/notes/families.md", "---\ntype: Note\nstatus: final\nsuperseded_by: target.md\nstale_after: soon\nsources:\n  - { title: no resource }\n---\n")
        found = self.problems()
        for rule in (
            "links/fragment", "links/wikilink", "links/broken", "links/outside-bundle", "links/hidden-target",
            "okf/index-frontmatter", "okf/not-concept", "okf/frontmatter-invalid", "okf/status",
            "okf/superseded-by", "okf/stale-after", "okf/source-resource",
        ):
            self.assertIn(rule, found, rule)
        self.assertEqual(1, len(found["links/broken"]), [p.text() for p in found["links/broken"]])
        self.assertIn("links/case", found)
        self.assertEqual(1, lint.exit_code(lint.lint(self.vault)))

    def test_unencoded_space_is_an_error(self) -> None:
        self.write("resources/notes/space.md", "---\ntype: Note\n---\n[x](<my note.md>)\n")
        self.assertIn("okf/link-encoding", self.problems())

    def test_source_hash_and_lfs_pointer(self) -> None:
        note = self.capture_pdf()
        pdf = note.parent / "source.pdf"
        pdf.write_bytes(PDF_BYTES + b"tampered")
        self.assertIn("kb/source-hash", self.problems())
        oid = core.sha256_bytes(PDF_BYTES)
        pdf.write_text(f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 47\n", encoding="utf-8")
        found = self.problems()
        self.assertNotIn("kb/source-hash", found)
        self.assertEqual("info", found["content/lfs-pointer"][0].severity)
        self.assertEqual("error", self.problems(require_content=True)["content/lfs-pointer"][0].severity)

    def test_claims_and_staleness(self) -> None:
        past = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.write(
            "resources/notes/claim.md",
            f"---\ntype: Note\nstale_after: \"{past}\"\nsources:\n  - {{ id: s1, resource: https://example.org/ }}\n---\n"
            "Claim one.[^s1] Claim two.[^other] Claim three.[^nodef]\n\n[^s1]: S1\n[^other]: other\n",
        )
        found = self.problems()
        self.assertIn("claims/stale", found)
        self.assertIn("claims/unattributed", found)
        self.assertIn("content/footnote-undefined", found)
        self.assertEqual(["resources/notes/claim.md"], [i["path"] for i in claims.stale_notes(self.vault)])

    def test_disable_rules_and_strict(self) -> None:
        self.write("resources/notes/w.md", "---\ntype: Note\n---\n[[x]]\n")
        self.assertEqual(0, lint.exit_code(lint.lint(self.vault)))
        self.assertEqual(1, lint.exit_code(lint.lint(self.vault), strict=True))
        self.vault.config["lint"] = {"disable": ["links/*", "kb/orphan-note"]}
        self.assertNotIn("links/wikilink", self.problems())

    def test_stale_index_and_orphans(self) -> None:
        self.write("resources/notes/new.md", "---\ntype: Note\n---\n# New\n")
        found = self.problems()
        self.assertIn("index/stale", found)
        self.assertIn("kb/orphan-note", found)
        moc = self.root / "resources/mocs/reading.md"
        moc.write_text(moc.read_text(encoding="utf-8") + "\n* [New](../notes/new.md)\n", encoding="utf-8")
        self.assertNotIn("kb/orphan-note", self.problems())

    def test_diagram_page_must_be_built(self) -> None:
        self.write("resources/diagrams/gpu.seecode.json", "{}")
        self.assertIn("diagrams/unbuilt", self.problems())
        self.write("resources/diagrams/gpu.html", "<html></html>")
        self.assertNotIn("diagrams/unbuilt", self.problems())

    def test_dot_folders_are_never_read(self) -> None:
        self.write(".raw/bad.md", "---\ntype: [\n---\n")
        self.assertNotIn(".raw/bad.md", [p.path for p in lint.lint(self.vault)])


# --------------------------------------------------------------------------- FSRS and review

class FsrsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.s = fsrs.Scheduler()

    def test_curve_definition(self) -> None:
        for stability in (0.5, 2.3, 40.0):
            self.assertAlmostEqual(0.9, self.s.retrievability(stability, stability), places=9)
            self.assertEqual(max(1, round(stability)), self.s.interval(stability))
        self.assertAlmostEqual(1.0, self.s.retrievability(0, 5))

    def test_first_reviews_use_the_published_initial_stabilities(self) -> None:
        self.assertEqual([0.212, 1.2931, 2.3065, 8.2956], [self.s.first(g).stability for g in (1, 2, 3, 4)])
        self.assertEqual(1.0, self.s.first(4).difficulty)

    def test_monotonic_behaviour(self) -> None:
        card = self.s.first(3)
        after = {g: self.s.review(card, g, 3) for g in (1, 2, 3, 4)}
        self.assertLess(after[1].stability, card.stability)
        self.assertLess(after[2].stability, after[3].stability)
        self.assertLess(after[3].stability, after[4].stability)
        self.assertGreater(after[1].difficulty, after[3].difficulty)
        late = self.s.review(card, 3, 10)
        self.assertGreater(late.stability, after[3].stability, "a later successful recall grows stability more")
        same_day = self.s.review(card, 3, 0)
        self.assertGreaterEqual(same_day.stability, card.stability)

    def test_weights_are_validated(self) -> None:
        with self.assertRaises(ValueError):
            fsrs.Scheduler([1.0] * 5)
        with self.assertRaises(ValueError):
            fsrs.Scheduler(desired_retention=1.0)


class ReviewTests(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.note = self.write(
            "resources/notes/kv-cache.md",
            "---\ntype: Note\nx-kb-learned: 2026-12-01\n---\n# KV cache\n\n## Recall\n\n1. Why does it grow?\n",
        )
        self.write("resources/notes/no-recall.md", "---\ntype: Note\nx-kb-learned: 2026-12-01\n---\n# No recall\n")

    def test_schedule_is_replayed_from_daily_notes(self) -> None:
        due = review.due_items(self.vault, date(2026, 12, 3))
        self.assertEqual(["KV cache"], [i.title for i in due])
        self.write("daily/2026-12-03.md", "---\ntype: Daily\n---\n## Review\n\n### [KV cache](../resources/notes/kv-cache.md)\n\n**Rating:** good\n")
        self.assertEqual([], review.due_items(self.vault, date(2026, 12, 4)))
        item = review.due_items(self.vault, date(2027, 1, 30))[0]
        self.assertEqual(2, len(item.history), "the learned day counts as the first review")
        self.assertEqual(date(2026, 12, 3), item.last)
        # A miss on the legacy format shortens the interval.
        self.write("daily/2026-12-03.md", "---\ntype: Daily\n---\n## Recall review\n\n### [KV cache](../resources/notes/kv-cache.md)\n**Result:** miss\n")
        missed = review.due_items(self.vault, date(2027, 1, 30))[0]
        self.assertLess(missed.due, item.due)

    def test_write_adds_unrated_items_once(self) -> None:
        on = date(2026, 12, 5)
        items = review.due_items(self.vault, on)
        apply(self.vault, review.plan_write(self.vault, items, on))
        daily = self.root / "daily/2026-12-05.md"
        text = daily.read_text(encoding="utf-8")
        self.assertIn("### [KV cache](../resources/notes/kv-cache.md)", text)
        self.assertIn("**Rating:** \n", text)
        self.assertEqual('"2026-12-05"', [l for l in text.splitlines() if l.startswith("title:")][0].split(": ", 1)[1])
        self.assertEqual([], review.plan_write(self.vault, items, on).changes)
        # An unrated entry is not a review.
        self.assertEqual(["KV cache"], [i.title for i in review.due_items(self.vault, on)])

    def test_daily_limit(self) -> None:
        for n in range(8):
            self.write(f"resources/notes/n{n}.md", f"---\ntype: Note\nx-kb-learned: 2026-11-0{n + 1}\n---\n# N{n}\n\n## Recall\n")
        self.assertEqual(5, len(review.due_items(self.vault, date(2026, 12, 20))))
        self.assertEqual(9, len(review.due_items(self.vault, date(2026, 12, 20), limit=0)))


# --------------------------------------------------------------------------- claims

class RecheckTests(VaultCase):
    def test_captured_file_change_and_mark_stale(self) -> None:
        note = self.capture_pdf()
        checks, updates = claims.check_sources(self.vault, note)
        self.assertEqual("unchanged", checks[0].result)
        self.assertEqual("skipped", checks[1].result)
        (note.parent / "source.pdf").write_bytes(PDF_BYTES + b"x")
        checks, updates = claims.check_sources(self.vault, note)
        self.assertEqual("changed", checks[0].result)
        apply(self.vault, claims.plan_record(self.vault, note, checks, updates, mark_stale=True))
        meta = read_note(note).meta
        self.assertIn("x-kb-checked", meta)
        self.assertIn("stale_after", meta)

    def test_no_stale_after_is_invented_without_a_change(self) -> None:
        note = self.capture_pdf()
        checks, updates = claims.check_sources(self.vault, note)
        apply(self.vault, claims.plan_record(self.vault, note, checks, updates, mark_stale=True))
        self.assertNotIn("stale_after", read_note(note).meta)

    def test_compare_uses_text_hash_and_arxiv_version(self) -> None:
        page = b"<html><body><p>Same text</p></body></html>"
        _, text = capture.html_text(page)
        meta = {"x-kb-text-sha256": capture.text_sha256(text)}
        fresh = capture.Payload(page, "html", "x", resource="https://example.org/")
        self.assertEqual("unchanged", claims.compare(meta, {}, fresh)[0])
        fresh = capture.Payload(b"<p>Other</p>", "html", "x", resource="https://example.org/")
        self.assertEqual("changed", claims.compare(meta, {}, fresh)[0])
        abs_page = capture.Payload(b"<a>[v1]</a> <a>[v2]</a> <a>[v3]</a>", "html", "x", resource="https://arxiv.org/abs/2401.12345")
        self.assertEqual("changed", claims.compare({"x-kb-arxiv": "2401.12345", "x-kb-arxiv-version": 2}, {}, abs_page)[0])
        lookalike = capture.Payload(abs_page.data, "html", "x", resource="https://evil.example/arxiv.org/abs/2401.12345")
        self.assertNotIn("arXiv", claims.compare({"x-kb-arxiv": "2401.12345", "x-kb-arxiv-version": 2}, {}, lookalike)[1])
        self.assertTrue(claims.is_arxiv_host("https://export.arxiv.org/abs/1"))
        self.assertFalse(claims.is_arxiv_host("https://arxiv.org.evil.example/abs/1"))


# --------------------------------------------------------------------------- verify, agent, ARIS, CLI

class VerifyTests(VaultCase):
    def test_agents_and_scripts_cannot_verify(self) -> None:
        note = self.capture_pdf()
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            with self.assertRaises(KbError) as caught:
                vaultops.plan_verify(self.vault, note, "Attention Sinks")
            self.assertEqual("agent_session", caught.exception.code)
        clean = {k: v for k, v in os.environ.items() if k not in vaultops.AGENT_MARKERS}
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(sys.stdin, "isatty", return_value=False):
            with self.assertRaises(KbError) as caught:
                vaultops.plan_verify(self.vault, note, "Attention Sinks")
            self.assertEqual("no_terminal", caught.exception.code)
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(sys.stdin, "isatty", return_value=True):
            with self.assertRaises(KbError):
                vaultops.plan_verify(self.vault, note, "wrong title")
            apply(self.vault, vaultops.plan_verify(self.vault, note, "Attention Sinks"))
        event = read_note(note).meta["verified"][0]
        self.assertEqual("human:tester", event["by"])


class AgentTests(VaultCase):
    def test_inventory_lists_names_only(self) -> None:
        self.write(".claude/skills/demo/SKILL.md", "---\nname: demo\ndescription: A demo skill.\n---\nBody\n")
        self.write(".claude/settings.json", json.dumps({"enabledPlugins": {"p@m": True}, "env": {"TOKEN": "s3cret"}}))
        self.write(".claude/settings.local.json", json.dumps({"env": {"TOKEN": "local-s3cret"}}))
        self.write(".mcp.json", json.dumps({"mcpServers": {"hf": {"command": "x", "env": {"HF_TOKEN": "s3cret"}}}}))
        apply(self.vault, agent_mod.plan_inventory(self.vault))
        text = (self.root / "agent/inventory.md").read_text(encoding="utf-8")
        for expected in ("demo - A demo skill.", "p@m - enabled", "* hf"):
            self.assertIn(expected, text)
        self.assertNotIn("s3cret", text)
        self.assertEqual([], agent_mod.plan_inventory(self.vault).changes, "unchanged inventory is not rewritten")

    def test_import_copies_adds_type_and_refuses_secrets(self) -> None:
        skill = self.tmp / "skills/my-skill"
        (skill / "references").mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: my-skill\ndescription: Does a thing.\n---\nBody\n", encoding="utf-8")
        (skill / "references/a.md").write_text("ref\n", encoding="utf-8")
        apply(self.vault, agent_mod.plan_import(self.vault, skill))
        copied = self.root / "agent/skills/my-skill/SKILL.md"
        self.assertEqual("Skill", read_note(copied).meta["type"])
        self.assertTrue((skill / "SKILL.md").is_file(), "import copies, never moves")
        bad = self.tmp / "skills/bad"
        bad.mkdir()
        (bad / "SKILL.md").write_text("---\nname: bad\n---\n", encoding="utf-8")
        (bad / ".env").write_text("TOKEN=x\n", encoding="utf-8")
        with self.assertRaises(KbError) as caught:
            agent_mod.plan_import(self.vault, bad)
        self.assertEqual("secret_file", caught.exception.code)


class ArisTests(VaultCase):
    def test_dedup_by_hash_and_arxiv_id(self) -> None:
        self.capture_pdf()
        workspace = self.tmp / "aris"
        (workspace / "literature/pdfs").mkdir(parents=True)
        (workspace / "literature/pdfs/same.pdf").write_bytes(PDF_BYTES)
        (workspace / "literature/pdfs/2401.12345v1.pdf").write_bytes(PDF_BYTES + b"v1")
        (workspace / "literature/pdfs/new.pdf").write_bytes(PDF_BYTES + b"new")
        (workspace / ".git").mkdir()
        (workspace / ".git/ignored.pdf").write_bytes(b"x")
        result = aris.dedup(self.vault, workspace)
        self.assertEqual({"literature/pdfs/same.pdf": "sha256", "literature/pdfs/2401.12345v1.pdf": "arxiv id (different bytes)"}, {k["file"]: k["match"] for k in result["known"]})
        self.assertEqual(["literature/pdfs/new.pdf"], [n["file"] for n in result["new"]])


class CliTests(VaultCase):
    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main([*args])
        return code, out.getvalue()

    def test_dry_run_then_expect_plan(self) -> None:
        code, out = self.run_cli("new", "Note", "Roofline", "--vault", str(self.root), "--dry-run", "--json")
        self.assertEqual(0, code)
        sha = json.loads(out)["plan_sha256"]
        self.assertFalse((self.root / "resources/notes/roofline.md").exists())
        code, out = self.run_cli("new", "Note", "Roofline", "--vault", str(self.root), "--expect-plan", sha, "--json")
        self.assertEqual(0, code, out)
        self.assertTrue((self.root / "resources/notes/roofline.md").is_file())

    def test_read_only_commands(self) -> None:
        for args in (["lint"], ["stale"], ["review"], ["doctor"], ["index", "--check"]):
            code, out = self.run_cli(*args, "--vault", str(self.root), "--json")
            json.loads(out)
            self.assertEqual(0, code, (args, out))

    def test_pointer_file_finds_the_vault(self) -> None:
        checkout = self.tmp / "ghq/github.com/me/repo"
        checkout.mkdir(parents=True)
        (self.tmp / "ghq/github.com/.kb.json").write_text(json.dumps({"vault": "../../vault"}), encoding="utf-8")
        self.assertEqual(self.root, find_vault(start=checkout).root)

    def test_script_entry_point_runs(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/kb.py"), "--version"],
            capture_output=True, text=True, check=False, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(core.KB_VERSION, result.stdout)


if __name__ == "__main__":
    unittest.main()
