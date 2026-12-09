#!/bin/bash
# Install (or reinstall) the weekly training LaunchAgent: Sundays 10:00 local time.
# Remove with: launchctl bootout gui/$(id -u)/in.wxp.train-mcp && rm ~/Library/LaunchAgents/in.wxp.train-mcp.plist
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PLIST=~/Library/LaunchAgents/in.wxp.train-mcp.plist
mkdir -p ~/Library/LaunchAgents
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>in.wxp.train-mcp</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$HERE/train_weekly.sh</string></array>
  <key>StartCalendarInterval</key><dict><key>Weekday</key><integer>0</integer><key>Hour</key><integer>10</integer><key>Minute</key><integer>0</integer></dict>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StandardOutPath</key><string>$HERE/../../logs/launchd_train.out</string>
  <key>StandardErrorPath</key><string>$HERE/../../logs/launchd_train.err</string>
</dict></plist>
PL
launchctl bootout gui/$(id -u)/in.wxp.train-mcp 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PLIST"
echo "installed: $PLIST (Sundays 10:00; run now with: launchctl kickstart gui/$(id -u)/in.wxp.train-mcp)"
