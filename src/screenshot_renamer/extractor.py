"""Image content extraction helpers."""

from __future__ import annotations

import mimetypes
from pathlib import Path


class FileContentExtractor:
    """Extract image payload metadata for the renamer pipeline."""

    IMAGE_EXTENSIONS = {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".bmp",
        ".tif",
        ".tiff",
        ".heic",
    }

    def extract(self, filepath: str) -> dict[str, str]:
        """Return an extraction result in the same shape used by the old extension."""
        mime = self._detect_mime(filepath)
        category = self._categorize(mime)

        if category == "image":
            return {"type": "image", "content": filepath, "mime": mime}

        return {"type": "text", "content": f"Unsupported file type: {mime}", "mime": mime}

    @classmethod
    def is_image_path(cls, filepath: str) -> bool:
        suffix = Path(filepath).suffix.lower()
        return suffix in cls.IMAGE_EXTENSIONS

    @staticmethod
    def _detect_mime(filepath: str) -> str:
        mime, _ = mimetypes.guess_type(filepath)
        return mime or "application/octet-stream"

    @staticmethod
    def _categorize(mime: str) -> str:
        if mime.startswith("image/"):
            return "image"
        return "binary"
