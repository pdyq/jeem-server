#!/usr/bin/env bash
set -euo pipefail

LABEL="fyi.pdyq.jeem-tunnel"
HERE="$(cd "$(dirname "$0")" && pwd)"
CLOUDFLARED="${CLOUDFLARED:-$(command -v cloudflared || true)}"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$HOME/Library/Logs"
PLIST="$AGENTS/$LABEL.plist"
DOMAIN="gui/$(id -u)"

if [[ -z "$CLOUDFLARED" || ! -x "$CLOUDFLARED" ]]; then
    echo "cloudflared was not found. Install it with: brew install cloudflared" >&2
    exit 1
fi

if [[ ! -f "$HERE/cloudflared.yml" ]]; then
    echo "Missing $HERE/cloudflared.yml" >&2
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
        <string>$CLOUDFLARED</string>
        <string>tunnel</string>
        <string>--config</string>
        <string>$HERE/cloudflared.yml</string>
        <string>run</string>
        <string>jeem</string>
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
    <string>$LOGS/jeem-tunnel.out.log</string>
    <key>StandardErrorPath</key>
    <string>$LOGS/jeem-tunnel.err.log</string>
</dict>
</plist>
PLIST

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl enable "$DOMAIN/$LABEL"
launchctl kickstart -k "$DOMAIN/$LABEL"

printf 'Installed %s\n' "$LABEL"
printf 'Plist: %s\n' "$PLIST"
printf 'Logs:  %s\n' "$LOGS/jeem-tunnel.out.log"
printf '       %s\n' "$LOGS/jeem-tunnel.err.log"
