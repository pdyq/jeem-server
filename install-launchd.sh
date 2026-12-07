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

# The public instance serves the page and the release only. Uploads stay a
# local feature: set JEEM_STAGING=1 to install an agent that also stages.
NO_STAGE=""
MODE="page and release only"
if [[ "${JEEM_STAGING:-0}" != "1" ]]; then
    NO_STAGE="        <string>--no-stage</string>"
else
    MODE="page, release, and staging"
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
$NO_STAGE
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
printf 'Logs:  %s\n' "$LOGS/jeem-server.out.log"
printf '       %s\n' "$LOGS/jeem-server.err.log"
