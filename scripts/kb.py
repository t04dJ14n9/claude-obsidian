#!/usr/bin/env python3
"""Entry point for the light knowledge base (`kb`). Standard library only.

    python scripts/kb.py --help
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        # Vault text must not crash on a legacy Windows console code page.
        reconfigure(encoding="utf-8", errors="replace")

from claude_obsidian.kb.cli import main  # noqa: E402

raise SystemExit(main())
