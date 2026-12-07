#!/bin/sh
# Turn the background service on or off:  sh autostart.sh on | off
set -eu
LABEL=de.invoicesorting.agent
DIR=$(cd "$(dirname "$0")" && pwd)
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/InvoiceSorting.log"
DOMAIN="gui/$(id -u)"

case "${1:-}" in
  off) launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true; rm -f "$PLIST"; echo "Autostart off."; exit 0 ;;
  on) launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true ;;
  *) echo "Usage: sh autostart.sh on | off"; exit 1 ;;
esac

PYTHON=$(command -v python3)
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<PLIST_END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PYTHON</string><string>-u</string><string>$DIR/invoice_sorter.py</string><string>--watch</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
PLIST_END
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "Autostart on: new mails are processed immediately. Log: $LOG"
