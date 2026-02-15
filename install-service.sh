#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WATCHER_PATH="$PROJECT_DIR/src/screenshot_renamer/watcher.py"
VENV_DIR="$PROJECT_DIR/.venv"
PYTHON_PATH="$VENV_DIR/bin/python"
PIP_PATH="$VENV_DIR/bin/pip"
SERVICE_TEMPLATE="$PROJECT_DIR/screenshot-renamer.service"
USER_SYSTEMD_DIR="$HOME/.config/systemd/user"
USER_SERVICE_PATH="$USER_SYSTEMD_DIR/screenshot-renamer.service"
CONFIG_DIR="$HOME/.config/screenshot-renamer"
CONFIG_JSON="$CONFIG_DIR/config.json"

mkdir -p "$CONFIG_DIR" "$USER_SYSTEMD_DIR"

if [[ ! -f "$CONFIG_JSON" ]]; then
  cat > "$CONFIG_JSON" <<CFG
{
  "api_key": "YOUR_ANTHROPIC_API_KEY_HERE",
  "model": "claude-haiku-4-5-20251001",
  "max_filename_length": 60
}
CFG
  echo "Created $CONFIG_JSON"
  echo "⚠️  IMPORTANT: Edit $CONFIG_JSON and set your actual API key before enabling the service!"
  echo "Get your API key from: https://console.anthropic.com/settings/keys"
fi

if [[ ! -f "$WATCHER_PATH" ]]; then
  echo "Error: watcher.py not found at $WATCHER_PATH" >&2
  exit 1
fi

if [[ ! -x "$PYTHON_PATH" ]]; then
  echo "Creating virtual environment at $VENV_DIR..."
  python3 -m venv "$VENV_DIR"
fi

if ! "$PYTHON_PATH" -c 'import inotify_simple' >/dev/null 2>&1; then
  echo "Installing inotify_simple into project venv..."
  "$PIP_PATH" install inotify_simple
fi

if ! "$PYTHON_PATH" -c 'import PIL' >/dev/null 2>&1; then
  echo "Installing Pillow into project venv..."
  "$PIP_PATH" install Pillow
fi

sed -e "s|__PYTHON_PATH__|$PYTHON_PATH|g" \
    -e "s|__WATCHER_PATH__|$WATCHER_PATH|g" \
    "$SERVICE_TEMPLATE" > "$USER_SERVICE_PATH"

echo "Installed user service: $USER_SERVICE_PATH"

systemctl --user daemon-reload
systemctl --user enable --now screenshot-renamer

echo
echo "Service status:"
systemctl --user status --no-pager screenshot-renamer || true

echo
echo "Follow logs with:"
echo "journalctl --user -u screenshot-renamer -f"
