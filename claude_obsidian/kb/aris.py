"""ARIS (auto-research) workspaces (design section 4.10, decision D15).

ARIS runs its literature search and experiments in its own workspace. The
knowledge base does not take over that workspace; it takes in what the owner
wants to keep. `kb aris dedup WORKSPACE` lists the workspace's PDFs that are
already captured (same SHA-256, or same arXiv id) and the new ones.
`--capture` captures the new ones as Paper sources, one plan per file.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .capture import ARXIV_ID, find_by_arxiv, find_by_hash
from .core import Vault, sha256_file

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__"}


def workspace_pdfs(workspace: Path) -> list[Path]:
    found: list[Path] = []
    for path in sorted(workspace.rglob("*.pdf")):
        if any(part in SKIP_DIRS or part.startswith(".") for part in path.relative_to(workspace).parts[:-1]):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        found.append(path)
    return found


def dedup(vault: Vault, workspace: Path) -> dict[str, list[dict[str, Any]]]:
    workspace = workspace.expanduser().resolve()
    known: list[dict[str, Any]] = []
    new: list[dict[str, Any]] = []
    for pdf in workspace_pdfs(workspace):
        digest = sha256_file(pdf)
        rel = pdf.relative_to(workspace).as_posix()
        match = find_by_hash(vault, digest)
        if match is None:
            arxiv = ARXIV_ID.search(pdf.name)
            folder = find_by_arxiv(vault, arxiv.group(1)) if arxiv else None
            if folder is not None:
                known.append({"file": rel, "in_vault": vault.rel(folder), "match": "arxiv id (different bytes)"})
                continue
            new.append({"file": rel, "sha256": digest})
        else:
            known.append({"file": rel, "in_vault": vault.rel(match), "match": "sha256"})
    return {"known": known, "new": new}
