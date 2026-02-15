"""Filename sanitization for LLM-generated names."""

from __future__ import annotations

import os
import re

MAX_FILENAME_CHARS = 60


def sanitize_filename(raw: str, original_ext: str, max_chars: int = MAX_FILENAME_CHARS) -> str:
    """Clean LLM output into a safe, filesystem-friendly filename."""
    name = raw.strip().strip('"`\'')

    if ": " in name:
        name = name.rsplit(": ", 1)[-1].strip()

    name = os.path.splitext(name)[0]
    name = re.sub(r"[ _/\\|]+", "-", name)
    name = re.sub(r"[^a-zA-Z0-9\-.]", "", name)
    name = re.sub(r"-{2,}", "-", name)
    name = name.lower()
    name = name[:max_chars].rstrip("-.")

    if not name:
        name = "renamed-file"

    if original_ext and not original_ext.startswith("."):
        original_ext = "." + original_ext

    return name + original_ext
