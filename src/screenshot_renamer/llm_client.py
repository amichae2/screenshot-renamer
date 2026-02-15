"""Claude API client for image-based filename generation."""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import time
import urllib.error
import urllib.request
from typing import Any

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    HAS_PIL = False


class LLMClient:
    """Minimal Anthropic Claude client."""

    DEFAULT_MODEL = "claude-haiku-4-5-20251001"
    TIMEOUT = 60
    _MAX_RETRIES = 3

    _API_BASE = "https://api.anthropic.com/v1/messages"
    _ANTHROPIC_VERSION = "2023-06-01"

    def __init__(self, api_key: str, model: str | None = None) -> None:
        self.api_key = api_key
        self.model = model if model is not None else self.DEFAULT_MODEL

    def generate_from_image(self, filepath: str, original_name: str) -> str | None:
        """Return a suggested filename stem derived from image content."""
        mime_type, _ = mimetypes.guess_type(filepath)
        if not mime_type or not mime_type.startswith("image/"):
            mime_type = "image/jpeg"

        max_direct_bytes = 10 * 1024 * 1024

        try:
            file_size = os.path.getsize(filepath)
            if file_size > max_direct_bytes and HAS_PIL:
                img = Image.open(filepath)  # type: ignore[union-attr]
                if img.mode in ("RGBA", "LA", "PA"):
                    bg = Image.new("RGB", img.size, (255, 255, 255))  # type: ignore[union-attr]
                    bg.paste(img, mask=img.split()[3] if img.mode == "RGBA" else None)
                    img = bg
                elif img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.thumbnail((1024, 1024), Image.Resampling.BILINEAR)  # type: ignore[union-attr]
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=85, optimize=False)
                image_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                mime_type = "image/jpeg"
            else:
                with open(filepath, "rb") as fh:
                    raw = fh.read()
                image_b64 = base64.b64encode(raw).decode("ascii")
        except Exception:
            return None

        prompt = (
            "You are a file-naming assistant. Your only job is to output a short, "
            "descriptive filename stem for this image.\n\n"
            f"Original filename: {original_name}\n\n"
            "Rules - read carefully:\n"
            "- Output ONLY the filename stem. No extension, no explanation, no extra words.\n"
            "- Use 3 to 6 lowercase words separated by hyphens "
            "(example: golden-gate-bridge-sunset).\n"
            "- Only letters, numbers, and hyphens - no spaces, underscores, or punctuation.\n"
            "- Be specific and descriptive based on what you see in the image.\n\n"
            "Filename stem:"
        )
        parts: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": mime_type,
                    "data": image_b64,
                },
            },
            {"type": "text", "text": prompt},
        ]
        return self._call_claude(parts, max_tokens=50)

    def _call_claude(self, parts: list[dict[str, Any]], max_tokens: int = 50) -> str | None:
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": 0.3,
            "messages": [{"role": "user", "content": parts}],
        }
        request_body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self._API_BASE,
            data=request_body,
            headers={
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": self._ANTHROPIC_VERSION,
            },
            method="POST",
        )
        for attempt in range(self._MAX_RETRIES):
            try:
                with urllib.request.urlopen(req, timeout=self.TIMEOUT) as resp:
                    raw_body = resp.read().decode("utf-8")
                data = json.loads(raw_body)
                return data["content"][0]["text"].strip()
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < self._MAX_RETRIES - 1:
                    exc.read()
                    time.sleep(2 + attempt * 1.5)
                    continue
                return None
            except Exception:
                return None
        return None
