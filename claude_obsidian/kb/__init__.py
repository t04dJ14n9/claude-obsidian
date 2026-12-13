"""kb: a light, cross-platform knowledge base layer that writes OKF 0.3 bundles.

PARA folders for work, maps of content for knowledge, one visible folder per
paper or book, Lumiere highlights, FSRS-6 recall review, and Git as the
transaction log. Standard library only; runs on Linux, macOS and Windows.
"""
from .core import KB_VERSION as __version__

__all__ = ["__version__"]
