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
        <string>$HERE/jeem_server.py</string>
        <string>serve</string>
        <string>--host</string>
        <string>0.0.0.0</string>
        <string>--port</string>
        <string>8002</string>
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

printf 'Installed %s\n' "$LABEL"
printf 'Plist: %s\n' "$PLIST"
printf 'Logs:  %s\n' "$LOGS/jeem-server.out.log"
printf '       %s\n' "$LOGS/jeem-server.err.log"
