"""Main entry point for screenshot renaming via Claude."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from inotify_simple import INotify, flags

if __package__ in (None, ""):
    # Allow direct execution: python screenshot_renamer/watcher.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from screenshot_renamer.llm_client import LLMClient
    from screenshot_renamer.sanitizer import sanitize_filename
else:
    from .llm_client import LLMClient
    from .sanitizer import sanitize_filename

DEFAULT_SCREENSHOT_DIR = Path("~/Pictures/Screenshots").expanduser()
CONFIG_DIR = Path("~/.config/screenshot-renamer").expanduser()
CONFIG_PATH = CONFIG_DIR / "config.json"
RENAMED_PATH = CONFIG_DIR / "renamed.json"
LOG_PATH = CONFIG_DIR / "renamer.log"
DEFAULT_MODEL = LLMClient.DEFAULT_MODEL
DEFAULT_MAX_FILENAME_LENGTH = 60
WRITE_SETTLE_SECONDS = 1.5
SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VALID_MODELS = {
    "claude-haiku-4-5-20251001",
    "claude-sonnet-4-5-20250929",
    "claude-opus-4-5-20251101",
}


class ScreenshotRenamer:
    def __init__(
        self,
        watch_dir: Path,
        client: LLMClient,
        max_filename_length: int,
        renamed_map: dict[str, str],
        renamed_path: Path,
        logger: logging.Logger,
        write_settle_seconds: float = WRITE_SETTLE_SECONDS,
    ) -> None:
        self.watch_dir = watch_dir
        self.client = client
        self.max_filename_length = max_filename_length
        self.renamed_map = renamed_map
        self.renamed_path = renamed_path
        self.logger = logger
        self.write_settle_seconds = write_settle_seconds
        self.stop_event = threading.Event()
        self._recently_handled: dict[str, float] = {}

    def request_stop(self) -> None:
        self.stop_event.set()

    def watch_forever(self) -> None:
        self.watch_dir.mkdir(parents=True, exist_ok=True)
        inotify = INotify()
        mask = flags.CREATE | flags.CLOSE_WRITE | flags.MOVED_TO
        inotify.add_watch(str(self.watch_dir), mask)
        self.logger.info("Watching %s", self.watch_dir)

        while not self.stop_event.is_set():
            events = inotify.read(timeout=500)
            if not events:
                continue

            for event in events:
                if self.stop_event.is_set():
                    break
                if not event.name:
                    continue
                path = self.watch_dir / event.name
                if not self._is_supported_image(path):
                    continue
                self._handle_new_file(path)

        self.logger.info("Watcher stopped")

    def run_catch_up(self) -> int:
        self.watch_dir.mkdir(parents=True, exist_ok=True)
        renamed = 0
        for path in sorted(self.watch_dir.iterdir()):
            if not path.is_file() or not self._is_supported_image(path):
                continue
            if not self._is_catch_up_candidate(path.name):
                continue
            if self._is_already_processed(path.name):
                continue
            if self._rename_image(path):
                renamed += 1
        self.logger.info("Catch-up complete: renamed %d file(s)", renamed)
        return renamed

    def _handle_new_file(self, path: Path) -> None:
        basename = path.name
        now = time.time()
        last = self._recently_handled.get(basename, 0.0)
        if now - last < 1.0:
            return
        self._recently_handled[basename] = now

        if len(self._recently_handled) > 1000:
            cutoff = now - 3600
            self._recently_handled = {
                k: v for k, v in self._recently_handled.items() if v > cutoff
            }

        if self._is_already_processed(basename):
            return

        time.sleep(self.write_settle_seconds)
        if not path.exists() or not path.is_file():
            return

        self._rename_image(path)

    def _rename_image(self, path: Path) -> bool:
        raw = self.client.generate_from_image(str(path), path.name)
        if not raw:
            self.logger.warning("No name generated for %s", path.name)
            return False

        proposed = sanitize_filename(raw, path.suffix, max_chars=self.max_filename_length)
        target = self._collision_safe_target(path, proposed)

        if target == path:
            self.logger.info("Skipped rename (same target): %s", path.name)
            self.renamed_map[path.name] = path.name
            self._save_renamed_map()
            return True

        try:
            old_name = path.name
            path.rename(target)
            self.renamed_map[old_name] = target.name
            self._save_renamed_map()
            self.logger.info("Renamed %s -> %s", old_name, target.name)
            return True
        except Exception as exc:
            self.logger.exception("Failed to rename %s: %s", path.name, exc)
            return False

    def _collision_safe_target(self, source: Path, proposed_name: str) -> Path:
        candidate = source.with_name(proposed_name)
        if candidate == source:
            return source
        if not candidate.exists():
            return candidate

        base = candidate.stem
        suffix = candidate.suffix
        idx = 1
        while True:
            next_candidate = source.with_name(f"{base}-{idx}{suffix}")
            if not next_candidate.exists():
                return next_candidate
            idx += 1

    @staticmethod
    def _is_supported_image(path: Path) -> bool:
        return path.suffix.lower() in SUPPORTED_EXTS

    def _is_already_processed(self, filename: str) -> bool:
        return filename in self.renamed_map or filename in self.renamed_map.values()

    @staticmethod
    def _is_catch_up_candidate(filename: str) -> bool:
        if filename.startswith("Screenshot"):
            return True
        return bool(re.match(r"^\d{4}-", filename))

    def _save_renamed_map(self) -> None:
        atomic_write_json(self.renamed_path, self.renamed_map)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rename screenshots with Claude")
    parser.add_argument("--dir", dest="watch_dir", help="Directory to watch")
    parser.add_argument("--catch-up", action="store_true", help="Rename existing un-renamed screenshots then exit")
    parser.add_argument("--watch", action="store_true", help="When combined with --catch-up, continue watching")
    return parser.parse_args()


def resolve_watch_dir(cli_dir: str | None) -> Path:
    if cli_dir:
        return Path(cli_dir).expanduser().resolve()

    env_dir = os.environ.get("SCREENSHOT_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    return DEFAULT_SCREENSHOT_DIR.resolve()


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default

    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
    tmp.replace(path)


def setup_logger() -> logging.Logger:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("screenshot_renamer")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        LOG_PATH,
        encoding="utf-8",
        maxBytes=10 * 1024 * 1024,
        backupCount=3,
    )
    file_handler.setFormatter(formatter)

    logger.addHandler(stream_handler)
    logger.addHandler(file_handler)
    return logger


def install_signal_handlers(app: ScreenshotRenamer, logger: logging.Logger) -> None:
    def _handle_signal(signum: int, _frame: Any) -> None:
        logger.info("Received signal %s, shutting down", signum)
        app.request_stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)


def main() -> int:
    args = parse_args()

    if not CONFIG_PATH.exists():
        print(
            "Missing config file: ~/.config/screenshot-renamer/config.json\n"
            "Create it with at least: {\"api_key\": \"YOUR_ANTHROPIC_KEY\"}",
            file=sys.stdout,
        )
        return 1

    config = load_json(CONFIG_PATH, default={})
    if not isinstance(config, dict):
        print("Invalid config format in ~/.config/screenshot-renamer/config.json", file=sys.stdout)
        return 1

    api_key = config.get("api_key")
    if not api_key:
        print("config.json is missing required key: api_key", file=sys.stdout)
        return 1

    logger = setup_logger()
    model = str(config.get("model") or DEFAULT_MODEL)
    if model not in VALID_MODELS:
        logger.warning(
            "Unknown model '%s' in config. Valid models: %s. Using default: %s",
            model,
            ", ".join(sorted(VALID_MODELS)),
            DEFAULT_MODEL,
        )
        model = DEFAULT_MODEL

    max_filename_length = int(config.get("max_filename_length") or DEFAULT_MAX_FILENAME_LENGTH)
    write_settle_seconds = float(config.get("write_settle_seconds") or WRITE_SETTLE_SECONDS)
    watch_dir = resolve_watch_dir(args.watch_dir)
    renamed_map = load_json(RENAMED_PATH, default={})
    if not isinstance(renamed_map, dict):
        logger.warning("renamed.json is invalid; starting with empty map")
        renamed_map = {}

    client = LLMClient(api_key=api_key, model=model)
    app = ScreenshotRenamer(
        watch_dir=watch_dir,
        client=client,
        max_filename_length=max_filename_length,
        renamed_map=renamed_map,
        renamed_path=RENAMED_PATH,
        logger=logger,
        write_settle_seconds=write_settle_seconds,
    )
    install_signal_handlers(app, logger)

    run_watch = True
    if args.catch_up:
        app.run_catch_up()
        run_watch = args.watch

    if not run_watch:
        return 0

    app.watch_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
