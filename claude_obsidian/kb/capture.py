"""Capture a file or an approved URL into a source folder (design section 4.4).

A source folder is `<sources>/<slug>/` with fixed names for the payload
(`source.pdf`, `source.html`, `source.md`, ...), the optional
`source.extract.md`, and one note named after the folder (`<slug>.md`), so
the note shows a real name in Obsidian's switcher and graph. Captures are
create-only. Web pages are captured only from hosts listed in
`kb.json` `network.allowed_hosts`, and only with `--fetch`.
"""
from __future__ import annotations

import email.utils
import html.parser
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import templates
from .core import KbError, Plan, Vault, check_portable_name, sha256_bytes, slugify, today, utc_now
from .notes import is_url, read_note

MAX_FETCH_BYTES = 64 * 1024 * 1024
ARXIV_ID = re.compile(r"(?<![0-9.])(\d{4}\.\d{4,5})(?:v(\d+))?(?![0-9])")
KIND_BY_SUFFIX = {
    ".pdf": "pdf",
    ".html": "html",
    ".htm": "html",
    ".md": "md",
    ".markdown": "md",
    ".txt": "txt",
    ".epub": "epub",
}


@dataclass
class Payload:
    data: bytes
    kind: str  # pdf, html, md, txt, epub, bin
    name: str  # original file name or URL path name
    resource: str | None = None  # canonical URL, when known
    last_modified: str | None = None  # RFC 3339 from HTTP Last-Modified
    retrieved: str | None = None


def host_allowed(vault: Vault, url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    for allowed in vault.config.get("network", {}).get("allowed_hosts", []) or []:
        allowed = str(allowed).lower().lstrip(".")
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, vault: Vault) -> None:
        self.vault = vault

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        if urlsplit(newurl).scheme != "https" or not host_allowed(self.vault, newurl):
            raise KbError("redirect_refused", f"redirect to a host that is not allowed: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(vault: Vault, url: str) -> Payload:
    if urlsplit(url).scheme != "https":
        raise KbError("not_https", "only https URLs are fetched")
    if not host_allowed(vault, url):
        raise KbError(
            "host_not_allowed",
            f"{urlsplit(url).hostname} is not in kb.json network.allowed_hosts; add it only with the owner's OK",
        )
    opener = urllib.request.build_opener(_CheckedRedirects(vault))
    request = urllib.request.Request(url, headers={"User-Agent": "kb/0.1 (personal knowledge base)"})
    try:
        with opener.open(request, timeout=30) as response:
            data = response.read(MAX_FETCH_BYTES + 1)
            content_type = response.headers.get("Content-Type", "")
            modified = response.headers.get("Last-Modified")
            final = response.geturl()
    except urllib.error.URLError as exc:
        raise KbError("fetch_failed", f"{url}: {exc}") from None
    if len(data) > MAX_FETCH_BYTES:
        raise KbError("too_large", f"{url} is larger than {MAX_FETCH_BYTES} bytes")
    kind = "pdf" if "pdf" in content_type or data[:5] == b"%PDF-" else "html" if "html" in content_type else "txt"
    last_modified = None
    if modified:
        try:
            parsed = email.utils.parsedate_to_datetime(modified)
            last_modified = parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError):
            last_modified = None
    name = Path(urlsplit(final).path).name or urlsplit(final).hostname or "page"
    return Payload(data, kind, name, resource=url, last_modified=last_modified, retrieved=utc_now())


class _Text(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer", "header"}
    BLOCK = {"p", "div", "section", "article", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "pre", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag in {"h1", "h2", "h3"} and not self.skip:
            self.parts.append("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def html_text(data: bytes) -> tuple[str, str]:
    """(title, normalized plain text) of an HTML page, standard library only."""
    parser = _Text()
    parser.feed(data.decode("utf-8", errors="replace"))
    text = "".join(parser.parts)
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return parser.title.strip(), "\n".join(out).strip() + "\n"


def text_sha256(text: str) -> str:
    """Hash of normalized text, stable across fetches of an unchanged page."""
    normalized = re.sub(r"\s+", " ", text).strip()
    return sha256_bytes(normalized.encode("utf-8"))


def read_payload(path: Path) -> Payload:
    if not path.is_file():
        raise KbError("not_found", f"{path} is not a file")
    kind = KIND_BY_SUFFIX.get(path.suffix.lower(), "bin")
    return Payload(path.read_bytes(), kind, path.name)


def find_by_hash(vault: Vault, digest: str) -> Path | None:
    sources = vault.folder("sources")
    if not sources.is_dir():
        return None
    for note_path in sorted(sources.glob("*/*.md")):
        note = read_note(note_path)
        if note.meta.get("x-kb-sha256") == digest:
            return note_path
    return None


def find_by_arxiv(vault: Vault, arxiv_id: str) -> Path | None:
    sources = vault.folder("sources")
    if not sources.is_dir():
        return None
    for folder in sorted(p for p in sources.iterdir() if p.is_dir()):
        if folder.name.startswith(arxiv_id + "-") or folder.name == arxiv_id:
            return folder
    return None


def run_extractor(vault: Vault, kind: str, source: Path) -> tuple[bytes | None, str | None, str]:
    """Run the configured extractor (an argument list, never a shell).

    Returns (bytes, extractor name, message)."""
    spec = vault.config.get("extractors", {}).get(kind)
    if not spec:
        return None, None, f"no extractor configured for {kind}; set kb.json extractors.{kind} to add source.extract.md"
    command = spec.get("command") if isinstance(spec, dict) else spec
    if not isinstance(command, list) or not all(isinstance(t, str) for t in command):
        raise KbError("bad_config", f"extractors.{kind}.command must be a list of strings")
    name = spec.get("name") if isinstance(spec, dict) else None
    with tempfile.TemporaryDirectory(prefix="kb-extract-") as tmp:
        output = Path(tmp) / "source.extract.md"
        argv = [t.replace("{input}", str(source)).replace("{output}", str(output)) for t in command]
        try:
            result = subprocess.run(argv, cwd=vault.root, capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, name, f"extractor failed to run: {exc}"
        if result.returncode != 0 or not output.is_file():
            return None, name, f"extractor exited {result.returncode}: {result.stderr.strip()[:300]}"
        return output.read_bytes(), name or " ".join(command[:2]), "extracted"


def plan_capture(
    vault: Vault,
    payload: Payload,
    *,
    note_type: str | None = None,
    title: str | None = None,
    source_id: str | None = None,
    resource: str | None = None,
) -> tuple[Plan, Path]:
    digest = sha256_bytes(payload.data)
    existing = find_by_hash(vault, digest)
    if existing is not None:
        raise KbError("duplicate", f"already captured as {vault.rel(existing)}")
    resource = resource or payload.resource
    if resource and not is_url(resource):
        raise KbError("bad_resource", "--resource must be an http(s) URL")
    arxiv = source_id or None
    arxiv_version = None
    match = ARXIV_ID.search(payload.name) or (ARXIV_ID.search(resource) if resource else None)
    if arxiv is None and match:
        arxiv = match.group(1)
    if match and match.group(1) == arxiv and match.group(2):
        arxiv_version = int(match.group(2))
    if arxiv and ARXIV_ID.fullmatch(arxiv):
        clash = find_by_arxiv(vault, arxiv)
        if clash is not None:
            raise KbError(
                "duplicate",
                f"arXiv {arxiv} is already captured as {vault.rel(clash)} (different bytes: another version or download)",
            )
    page_title = ""
    extract_text: str | None = None
    if payload.kind == "html":
        page_title, extract_text = html_text(payload.data)
    default_title = title or page_title or re.sub(r"[_-]+", " ", Path(payload.name).stem).strip() or "Untitled"
    if arxiv and default_title.startswith(arxiv):
        default_title = re.sub(r"^" + re.escape(arxiv) + r"(v\d+)?", "", default_title).strip(" -_") or default_title
    note_type = note_type or ("Paper" if payload.kind == "pdf" else "Article")
    slug = slugify(f"{arxiv} {default_title}" if arxiv else default_title)
    for segment in (slug,):
        problem = check_portable_name(segment)
        if problem:
            raise KbError("bad_name", f"{segment}: {problem}")
    folder = vault.folder("sources") / slug
    if folder.exists():
        raise KbError("exists", f"{vault.rel(folder)} already exists; pass --title or --id to name it differently")
    payload_name = {"pdf": "source.pdf", "html": "source.html", "md": "source.md", "txt": "source.txt", "epub": "source.epub"}.get(
        payload.kind, "source" + (Path(payload.name).suffix.lower() or ".bin")
    )
    plan = Plan("capture")
    plan.add_create(vault, folder / payload_name, payload.data)
    source_entry: dict[str, Any] = {
        "id": slug.split("-")[0] if arxiv else slug[:40].rstrip("-"),
        "resource": resource or f"./{payload_name}",
        "title": default_title,
    }
    if payload.last_modified:
        source_entry["last_modified"] = payload.last_modified
    extra: dict[str, Any] = {
        "resource": resource or f"./{payload_name}",
        "x-kb-file": payload_name,
        "x-kb-sha256": digest,
        "sources": [source_entry],
    }
    if payload.retrieved:
        extra["x-kb-retrieved"] = payload.retrieved
    if arxiv:
        extra["x-kb-arxiv"] = arxiv
    if arxiv_version:
        extra["x-kb-arxiv-version"] = arxiv_version
    extractor_note = None
    if extract_text is not None:
        plan.add_create(vault, folder / "source.extract.md", extract_text)
        extra["x-kb-extractor"] = "kb-html-text"
        extra["x-kb-text-sha256"] = text_sha256(extract_text)
    elif payload.kind in ("pdf", "epub"):
        with tempfile.TemporaryDirectory(prefix="kb-capture-") as tmp:
            staged = Path(tmp) / payload_name
            staged.write_bytes(payload.data)
            extracted, name, extractor_note = run_extractor(vault, payload.kind, staged)
        if extracted is not None:
            plan.add_create(vault, folder / "source.extract.md", extracted)
            extra["x-kb-extractor"] = name
        plan.messages.append(extractor_note)
    note_text = templates.render(vault, note_type, default_title, source_entry["id"], extra)
    note_path = folder / f"{slug}.md"
    plan.add_create(vault, note_path, note_text)
    plan.log_entry = f"**Capture**: added [{default_title}]({vault.rel(note_path)})" + (
        f" from {resource}" if resource else ""
    )
    plan.reindex = [vault.folder("sources")]
    plan.messages.append(
        f"Link the note from a MOC (for example the Reading MOC) and fill its summary; the note is {vault.rel(note_path)}"
    )
    return plan, note_path


def capture_date() -> str:
    return today().isoformat()
