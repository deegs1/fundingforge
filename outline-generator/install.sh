#!/bin/bash
# Application Outline Generator: one-command installer for the local app (macOS).
#
#   bash install.sh
#
# What it does (nothing else):
#   1. Makes ~/OutlineGenerator and a private Python environment inside it.
#   2. Installs the local app into that environment.
#   3. Creates settings (config.toml) and the pairing code.
#   4. Asks once for your Anthropic API key and stores it in a file only you can read.
#      (The key never goes into the Chrome extension.)
#   5. Makes ~/Documents/Grant Outlines for finished Word files.
#   6. Puts two shortcuts in ~/OutlineGenerator and on your Desktop:
#        "Start Outline Generator.command"  double-click to start the local app
#        "Outline Generator.webloc"         bookmark that opens the app, already paired
#      plus "Start Mock Portal.command" in ~/OutlineGenerator for the safety tests
#
# It never contacts a funder portal. Re-running it is safe: it keeps your library,
# settings, key and pairing code.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
OG_HOME="${OG_HOME:-$HOME/OutlineGenerator}"
DESKTOP="${OG_DESKTOP:-$HOME/Desktop}"
VENV="$OG_HOME/venv"

say() { printf '\n==> %s\n' "$1"; }

say "Finding Python 3.12 or newer"
PY=""
for c in python3.13 python3.12 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.12 or newer is needed. Install it from https://www.python.org/downloads/macos/ and run this again."
  exit 1
fi
echo "Using $PY"

say "Creating $OG_HOME"
mkdir -p "$OG_HOME"
if [ ! -x "$VENV/bin/python" ]; then
  "$PY" -m venv "$VENV"
fi

say "Installing the local app (a minute or two)"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -e "$HERE/local_app"
# Optional: lets outline-eval replay saved snapshots with the extension's own extractor.
if [ "${OG_WITH_REPLAY:-1}" = "1" ]; then
  "$VENV/bin/python" -m pip install --quiet -e "$HERE/local_app[replay]" && \
    "$VENV/bin/python" -m playwright install chromium >/dev/null 2>&1 || \
    echo "(Snapshot replay for the evaluation tool was not set up. Everything else works.)"
fi

say "Creating settings and pairing code"
TOKEN="$(OG_HOME="$OG_HOME" "$VENV/bin/python" -c 'from outline_generator.config import load; print(load().token)')"
PORT="$(OG_HOME="$OG_HOME" "$VENV/bin/python" -c 'from outline_generator.config import load; print(load().port)')"

KEYFILE="$OG_HOME/anthropic_api_key.txt"
if [ ! -s "$KEYFILE" ]; then
  if [ -t 0 ] && [ -z "${OG_SKIP_KEY:-}" ]; then
    say "Anthropic API key"
    echo "Paste your Anthropic API key and press Return (it will not show on screen)."
    echo "Press Return without pasting to skip; you can add it later to $KEYFILE"
    read -r -s KEY || KEY=""
    echo
    if [ -n "$KEY" ]; then
      umask 077; printf '%s\n' "$KEY" > "$KEYFILE"; chmod 600 "$KEYFILE"
      echo "Key saved."
    else
      echo "Skipped. The app still works; judgment calls are skipped and screenshots cannot be read until a key is added."
    fi
  fi
fi

mkdir -p "$HOME/Documents/Grant Outlines"

say "Making shortcuts"
LAUNCH="$OG_HOME/Start Outline Generator.command"
cat > "$LAUNCH" <<EOF
#!/bin/bash
# Starts the Outline Generator local app. Leave this window open while you work.
export OG_HOME="$OG_HOME"
echo "Outline Generator is running at http://127.0.0.1:$PORT  (close this window to stop it)"
exec "$VENV/bin/outline-app"
EOF
chmod +x "$LAUNCH"

MOCK="$OG_HOME/Start Mock Portal.command"
cat > "$MOCK" <<EOF
#!/bin/bash
# Starts the practice portal used for safety tests (http://localhost:8766/apply).
# It is a fake funder portal on this computer only. Close this window to stop it.
echo "Mock portal running at http://localhost:8766/apply  (close this window to stop it)"
exec "$VENV/bin/outline-mock-portal"
EOF
chmod +x "$MOCK"

BOOKMARK="$OG_HOME/Outline Generator.webloc"
cat > "$BOOKMARK" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>URL</key><string>http://127.0.0.1:$PORT/?code=$TOKEN</string></dict></plist>
EOF
chmod 600 "$BOOKMARK"

if [ -d "$DESKTOP" ]; then
  cp "$LAUNCH" "$DESKTOP/"
  cp "$BOOKMARK" "$DESKTOP/"
  chmod 600 "$DESKTOP/Outline Generator.webloc"
fi

say "Done"
cat <<EOF
Local app installed in: $OG_HOME
Word files will be saved in: $HOME/Documents/Grant Outlines
Your pairing code is: $TOKEN

Next (see TESTING.md for each step):
  1. Double-click "Start Outline Generator.command" on your Desktop.
  2. Double-click "Outline Generator.webloc" to open the app in Chrome.
  3. In Chrome, open chrome://extensions, turn on Developer mode,
     click "Load unpacked" and choose: $HERE/extension
  4. Open the extension's side panel and type the pairing code: $TOKEN
EOF
