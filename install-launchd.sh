#!/usr/bin/env bash
set -euo pipefail

LABEL="fyi.pdyq.jeem-server"
HERE="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${PYTHON:-$(command -v python3)}"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$HOME/Library/Logs"
PLIST="$AGENTS/$LABEL.plist"
DOMAIN="gui/$(id -u)"

if [[ ! -x "$PYTHON" ]]; then
    echo "python3 was not found. Set PYTHON=/path/to/python3." >&2
    exit 1
fi

mkdir -p "$AGENTS" "$LOGS"

# Staging is token-gated by default: the token is generated once and kept
# outside the repository. JEEM_NO_STAGE=1 installs a static agent instead.
TOKEN_DIR="$HOME/.config/jeem"
TOKEN_FILE="$TOKEN_DIR/stage-token"
BASE_URL="${JEEM_BASE_URL:-https://jeem.pdyq.fyi}"

STAGE_ARGS=""
MODE="page and release only"
if [[ "${JEEM_NO_STAGE:-0}" == "1" ]]; then
    STAGE_ARGS="        <string>--no-stage</string>"
else
    mkdir -p "$TOKEN_DIR"
    chmod 700 "$TOKEN_DIR"
    if [[ ! -s "$TOKEN_FILE" ]]; then
        "$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(24))' > "$TOKEN_FILE"
    fi
    chmod 600 "$TOKEN_FILE"
    STAGE_ARGS="        <string>--stage-token-file</string>
        <string>$TOKEN_FILE</string>
        <string>--base-url</string>
        <string>$BASE_URL</string>"
    MODE="page, release, and token-gated staging"
fi

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON</string>
        <string>-u</string>
        <string>$HERE/jeem_server.py</string>
        <string>serve</string>
        <string>--host</string>
        <string>0.0.0.0</string>
        <string>--port</string>
        <string>8002</string>
$STAGE_ARGS
    </array>
    <key>WorkingDirectory</key>
    <string>$HERE</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>5</integer>
    <key>StandardOutPath</key>
    <string>$LOGS/jeem-server.out.log</string>
    <key>StandardErrorPath</key>
    <string>$LOGS/jeem-server.err.log</string>
</dict>
</plist>
PLIST

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl enable "$DOMAIN/$LABEL"
launchctl kickstart -k "$DOMAIN/$LABEL"

printf 'Installed %s (%s)\n' "$LABEL" "$MODE"
printf 'Plist: %s\n' "$PLIST"
if [[ "${JEEM_NO_STAGE:-0}" != "1" ]]; then
    printf 'Token: %s\n' "$TOKEN_FILE"
    printf '       show it with: cat %s\n' "$TOKEN_FILE"
fi
printf 'Logs:  %s\n' "$LOGS/jeem-server.out.log"
printf '       %s\n' "$LOGS/jeem-server.err.log"
